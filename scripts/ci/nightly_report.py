#!/usr/bin/env python3
import argparse
import json
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

from scripts.ci.annotate_test_failures import read_failures
from scripts.rc.slack_message import escape, field, link, message

RED_CONCLUSIONS = {"failure", "cancelled", "timed_out"}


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


def slack_payload(
    repo: str, run_id: str, sha: str, jobs: list[dict], tests: list[str], *, green: str, red: str, max_tests: int
) -> dict:
    run_url = f"https://github.com/{repo}/actions/runs/{run_id}"
    commit = link(f"https://github.com/{repo}/commit/{sha}", sha[:10])
    run = link(run_url, f"run {run_id}")
    if not jobs:
        return message(
            f"Nightly main full suite: green ({sha[:10]})",
            [],
            colour=green,
            fields=[field("Nightly main full suite", "green"), field("Commit", commit), field("Run", run)],
        )
    job_lines = "\n".join(f"• {link(job['html_url'], job['name'])} ({escape(job['conclusion'])})" for job in jobs)
    if tests:
        test_lines = "\n".join(f"• `{escape(test)}`" for test in tests[:max_tests])
        if len(tests) > max_tests:
            test_lines += f"\n• and {len(tests) - max_tests} more in the run's JUnit artifacts"
    else:
        test_lines = "none in the JUnit reports: a timeout, a crash, a job without a report or a non-pytest job. Read the job logs."
    return message(
        f"Nightly main full suite: red, {len(jobs)} failing jobs ({sha[:10]})",
        [field(f"Failing jobs ({len(jobs)})", job_lines), field(f"Failing tests ({len(tests)})", test_lines)],
        colour=red,
        fields=[field("Nightly main full suite", "red"), field("Commit", commit), field("Run", run)],
    )


def main() -> int:
    parser = argparse.ArgumentParser(description="Build the Slack message for the nightly full-suite run on main.")
    parser.add_argument("--repo", required=True)
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--sha", required=True)
    parser.add_argument("--own-job", required=True)
    parser.add_argument("--junit-dir", type=Path, required=True)
    parser.add_argument("--slack-out", type=Path, required=True)
    parser.add_argument("--green", required=True, help="attachment colour of a green night, #RRGGBB")
    parser.add_argument("--red", required=True, help="attachment colour of a red night, #RRGGBB")
    parser.add_argument("--max-tests", type=int, required=True, help="failing tests listed in the message")
    args = parser.parse_args()

    jobs = failed_jobs(args.repo, args.run_id, args.own_job)
    tests = failed_tests(args.junit_dir) if jobs else []
    payload = slack_payload(
        args.repo, args.run_id, args.sha, jobs, tests, green=args.green, red=args.red, max_tests=args.max_tests
    )
    args.slack_out.write_text(json.dumps(payload), encoding="utf-8")
    print(f"nightly {'red' if jobs else 'green'}: {len(jobs)} failing jobs, {len(tests)} failing tests")
    return 0


if __name__ == "__main__":
    sys.exit(main())
