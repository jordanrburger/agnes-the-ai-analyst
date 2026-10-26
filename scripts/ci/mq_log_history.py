#!/usr/bin/env python3
from __future__ import annotations

import argparse
import csv
import json
import os
import re
import subprocess
import sys
import time
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))

from scripts.ci.test_results_upload import RESULT_COLUMNS, RUN_COLUMNS

WORKFLOW_FILE = "ci.yml"
EVENT = "merge_group"
TEST_JOBS = re.compile(r"^(test-shard|test-pg)\b")
FAILED_LINE = re.compile(r"(?:^|\s)(FAILED|ERROR) ([^\s:]+\.py(?:::\S*)?)")
QUEUE_BRANCH = re.compile(r"/pr-(\d+)-([0-9a-f]{40})$")
PAGE_SIZE = 100
GH_TIMEOUT_S = 300
RETRIES = 10
RETRY_WAIT_S = 20
WHOLE_RUN_JOB = "test"
DEFAULT_SINCE = "2026-10-01"


def gh_call(command: list[str], path: str) -> str:
    for attempt in range(RETRIES):
        done = subprocess.run(command, capture_output=True, text=True, check=False, timeout=GH_TIMEOUT_S)
        if done.returncode == 0:
            return done.stdout
        if "rate limit" not in done.stderr.lower() or attempt == RETRIES - 1:
            raise RuntimeError(f"gh api {path} failed: {done.stderr.strip()[:200]}")
        time.sleep(RETRY_WAIT_S * (attempt + 1))
    raise RuntimeError(f"gh api {path} failed")


def gh_json(path: str, params: dict[str, str] | None = None) -> dict:
    command = ["gh", "api", "-X", "GET", path]
    for key, value in (params or {}).items():
        command += ["-f", f"{key}={value}"]
    out = gh_call(command, path)
    return json.loads(out) if out.strip() else {}


def gh_text(path: str) -> str:
    return gh_call(["gh", "api", path], path)


def list_runs(repo: str, since: date, until: date) -> Iterator[dict]:
    day = since
    while day <= until:
        page = 1
        while True:
            found = gh_json(
                f"repos/{repo}/actions/workflows/{WORKFLOW_FILE}/runs",
                {
                    "event": EVENT,
                    "created": f"{day.isoformat()}..{day.isoformat()}",
                    "per_page": str(PAGE_SIZE),
                    "page": str(page),
                },
            ).get("workflow_runs", [])
            yield from found
            if len(found) < PAGE_SIZE:
                break
            page += 1
        day += timedelta(days=1)


def parse_failures(log: str) -> list[str]:
    seen: dict[str, None] = {}
    for line in log.splitlines():
        match = FAILED_LINE.search(line)
        if match:
            seen[match.group(2).split(" - ", 1)[0]] = None
    return list(seen)


def job_shard(name: str) -> tuple[str, str]:
    match = re.match(r"^([\w-]+)(?: \((\d+)\))?", name)
    return (match.group(1), match.group(2) or "") if match else (name, "")


def attempt_numbers(run: dict) -> range:
    return range(1, int(run.get("run_attempt") or 1) + 1)


def attempt_jobs(repo: str, run_id: int, attempt: int) -> list[dict]:
    return gh_json(f"repos/{repo}/actions/runs/{run_id}/attempts/{attempt}/jobs", {"per_page": str(PAGE_SIZE)}).get(
        "jobs", []
    )


def collect(repo: str, run: dict, attempt: int) -> tuple[list[dict[str, str]], list[dict[str, str]]]:
    branch = QUEUE_BRANCH.search(run.get("head_branch") or "")
    if branch is None:
        return [], []
    pr, base = branch.group(1), branch.group(2)
    stamp = run.get("run_started_at") or run.get("created_at") or ""
    context = {
        "run_id": str(run["id"]),
        "run_attempt": str(attempt),
        "workflow": "CI",
        "event": EVENT,
        "head_sha": run["head_sha"],
        "base_sha": base,
        "pr_number": pr,
        "recorded_at": stamp,
    }
    if run.get("conclusion") == "success" and attempt == int(run.get("run_attempt") or 1):
        whole = {"job": WHOLE_RUN_JOB, "shard": "", "tests_run": "", "tests_failed": "0", "tests_passed_on_rerun": "0"}
        return [{**context, **whole}], []
    jobs = attempt_jobs(repo, run["id"], attempt)
    test_jobs = [job for job in jobs if TEST_JOBS.match(job["name"])]
    runs: list[dict[str, str]] = []
    results: list[dict[str, str]] = []
    for job in test_jobs:
        conclusion = job.get("conclusion")
        name, shard = job_shard(job["name"])
        failing: list[str] = []
        if conclusion in ("failure", "cancelled"):
            try:
                failing = parse_failures(gh_text(f"repos/{repo}/actions/jobs/{job['id']}/logs"))
            except RuntimeError as error:
                print(f"no log for job {job['id']}: {error}", file=sys.stderr)
        if conclusion != "success" and not failing:
            continue
        runs.append(
            {
                **context,
                "job": name,
                "shard": shard,
                "tests_run": "",
                "tests_failed": str(len(failing)),
                "tests_passed_on_rerun": "0",
            }
        )
        results.extend(
            {
                **context,
                "job": name,
                "shard": shard,
                "test_id": test,
                "outcome": "failed",
                "passed_on_rerun": "false",
                "duration_s": "",
            }
            for test in failing
        )
    return runs, results


def write_table(path: Path, columns: list[str], rows: list[dict[str, str]]) -> None:
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=columns, restval="", lineterminator="\n")
        writer.writerows(rows)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Rebuild test_runs.csv and test_results.csv for merge-queue runs of ci.yml from GitHub job logs, "
        "for the days before the Keboola tables existed. Reads through the gh CLI; writes nothing to GitHub."
    )
    parser.add_argument("--repo", default=os.environ.get("GITHUB_REPOSITORY", "keboola/agnes-the-ai-analyst"))
    parser.add_argument("--since", type=date.fromisoformat, default=date.fromisoformat(DEFAULT_SINCE))
    parser.add_argument("--until", type=date.fromisoformat, default=datetime.now(UTC).date())
    parser.add_argument("--workers", type=int, default=2)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    args.out.mkdir(parents=True, exist_ok=True)
    run_rows: list[dict[str, str]] = []
    result_rows: list[dict[str, str]] = []
    work = [
        (run, attempt)
        for run in list_runs(args.repo, args.since, args.until)
        if run.get("status") == "completed"
        for attempt in attempt_numbers(run)
    ]
    seen = len({run["id"] for run, _ in work})

    def one(item: tuple[dict, int]) -> tuple[list[dict[str, str]], list[dict[str, str]]]:
        run, attempt = item
        try:
            return collect(args.repo, run, attempt)
        except RuntimeError as error:
            print(f"skipped run {run['id']} attempt {attempt}: {error}", file=sys.stderr)
            return [], []

    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        for runs, results in pool.map(one, work):
            run_rows += runs
            result_rows += results
    write_table(args.out / "test_runs.csv", RUN_COLUMNS, run_rows)
    write_table(args.out / "test_results.csv", RESULT_COLUMNS, result_rows)
    print(f"{seen} runs read, {len(run_rows)} job rows, {len(result_rows)} failing tests, written to {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
