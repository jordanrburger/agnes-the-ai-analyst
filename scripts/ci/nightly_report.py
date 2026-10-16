#!/usr/bin/env python3
import argparse
import json
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

from scripts.ci.annotate_test_failures import read_failures

TITLE = "[nightly] main full suite red"
RED_CONCLUSIONS = {"failure", "cancelled", "timed_out"}
MAX_TESTS_LISTED = 60


def gh(*args: str) -> str:
    return subprocess.run(["gh", *args], check=True, capture_output=True, text=True).stdout


def failed_jobs(repo: str, run_id: str, own_job: str) -> list[dict]:
    pages = gh("api", f"repos/{repo}/actions/runs/{run_id}/jobs?per_page=100", "--paginate", "--slurp")
    jobs = [job for page in json.loads(pages) for job in page["jobs"]]
    return [job for job in jobs if job["conclusion"] in RED_CONCLUSIONS and job["name"] != own_job]


def failed_tests(junit_dir: Path) -> list[str]:
    found: list[str] = []
    for report in sorted(junit_dir.rglob("*.xml")):
        try:
            found.extend(f"{failure.test_id}: {failure.message}" for failure in read_failures(report))
        except ET.ParseError as error:
            found.append(f"{report.name}: unreadable report ({type(error).__name__})")
    return found


def render(repo: str, run_id: str, sha: str, jobs: list[dict], tests: list[str]) -> str:
    run_url = f"https://github.com/{repo}/actions/runs/{run_id}"
    lines = [f"Nightly run {run_url} on `{sha[:10]}`.", "", f"Failing jobs ({len(jobs)}):"]
    lines += [f"- [{job['name']}]({job['html_url']}) ({job['conclusion']})" for job in jobs]
    lines += ["", f"Failing tests ({len(tests)}):"]
    lines += [f"- `{test}`" for test in tests[:MAX_TESTS_LISTED]]
    if len(tests) > MAX_TESTS_LISTED:
        lines.append(f"- and {len(tests) - MAX_TESTS_LISTED} more in the run's JUnit artifacts")
    if not tests:
        lines.append(
            "- none in the JUnit reports: a timeout, a crash, a job that does not write one, or a non-pytest job. Read the job logs."
        )
    return "\n".join(lines)


def open_issues(repo: str) -> list[int]:
    listing = json.loads(
        gh(
            "issue",
            "list",
            "--repo",
            repo,
            "--state",
            "open",
            "--search",
            f"{TITLE} in:title",
            "--json",
            "number,title",
        )
    )
    return sorted(issue["number"] for issue in listing if issue["title"] == TITLE)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--repo", required=True)
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--sha", required=True)
    parser.add_argument("--own-job", required=True)
    parser.add_argument("--junit-dir", type=Path, required=True)
    parser.add_argument("--owner", required=True)
    args = parser.parse_args()

    jobs = failed_jobs(args.repo, args.run_id, args.own_job)
    existing = open_issues(args.repo)
    run_url = f"https://github.com/{args.repo}/actions/runs/{args.run_id}"

    if not jobs:
        for number in existing:
            gh("issue", "close", str(number), "--repo", args.repo, "--comment", f"Green again: {run_url}")
        print("nightly green")
        return 0

    body = render(args.repo, args.run_id, args.sha, jobs, failed_tests(args.junit_dir))
    if not existing:
        gh("issue", "create", "--repo", args.repo, "--title", TITLE, "--assignee", args.owner, "--body", body)
        existing = open_issues(args.repo)
    else:
        gh("issue", "comment", str(existing[0]), "--repo", args.repo, "--body", body)
    for duplicate in existing[1:]:
        gh("issue", "close", str(duplicate), "--repo", args.repo, "--comment", f"Duplicate of #{existing[0]}")
    print(f"nightly red: {len(jobs)} failing jobs")
    return 0


if __name__ == "__main__":
    sys.exit(main())
