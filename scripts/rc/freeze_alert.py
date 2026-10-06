#!/usr/bin/env python3

from __future__ import annotations

import argparse
import json
import os
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import slack_message as slack
from gh_api import GitHub, GitHubError, error_line

EXIT_OK = 0
EXIT_ERROR = 2
FAILED_CONCLUSIONS = ("failure", "cancelled", "timed_out")


@dataclass(frozen=True)
class Failure:
    step: str
    error: str


def failed_step(job: dict[str, Any]) -> str:
    for entry in job.get("steps") or []:
        if entry.get("conclusion") in FAILED_CONCLUSIONS:
            return str(entry.get("name") or "")
    return ""


def read_failure(github: GitHub, *, repo: str, run_id: int, job_name: str, error_chars: int) -> Failure:
    jobs = github.pages(f"/repos/{repo}/actions/runs/{run_id}/jobs", "jobs", {})
    job = next((job for job in jobs if job.get("name") == job_name), None)
    if job is None:
        return Failure("", f"the job '{job_name}' is not in this run")
    step = failed_step(job)
    annotations = github.get_list(f"/repos/{repo}/check-runs/{int(job['id'])}/annotations", {"per_page": 100})
    error = error_line(annotations, error_chars)
    if not step and not error:
        error = f"the job ended {job.get('conclusion') or 'without a conclusion'} without a failed step"
    return Failure(step, error)


def render(night: str, job_name: str, failure: Failure, run_url: str, *, alert_colour: str) -> dict[str, Any]:
    where = f"at '{failure.step}'" if failure.step else f"in '{job_name}'"
    headline = slack.escape(f"{slack.ALERT_EMOJI} RC freeze {night}: the freeze failed {where}")
    error = failure.error or "no error line was recorded"
    fields = [
        slack.field("Night", slack.escape(night)),
        slack.field("Step", slack.escape(failure.step or "unknown")),
    ]
    sections = [f"*Error*\n{slack.escape(error)}", slack.link(run_url, "freeze run")]
    return slack.message(headline, sections, colour=alert_colour, fields=fields)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Write the Slack message for a freeze run whose job failed after the clock gate let it run."
    )
    parser.add_argument("--repo", required=True, help="owner/name of this repository")
    parser.add_argument("--run-id", required=True, type=int, help="the failed freeze run")
    parser.add_argument("--run-url", required=True, help="the failed freeze run's URL")
    parser.add_argument("--job", required=True, help="the name of the freeze job")
    parser.add_argument("--night", required=True, help="YYYY-MM-DD")
    parser.add_argument("--api-url", required=True, help="the GitHub REST API URL ($GITHUB_API_URL)")
    parser.add_argument("--token-env", required=True, help="the environment variable holding the token")
    parser.add_argument("--timeout-s", required=True, type=float, help="seconds per GitHub request")
    parser.add_argument("--error-chars", required=True, type=int, help="the longest error line to quote")
    parser.add_argument("--alert-colour", required=True, type=slack.hex_colour, help="#RRGGBB bar of the alert")
    parser.add_argument("--slack-out", required=True, type=Path)
    args = parser.parse_args(argv)
    try:
        github = GitHub(args.api_url, os.environ.get(args.token_env, "").strip(), args.timeout_s)
        failure = read_failure(
            github, repo=args.repo, run_id=args.run_id, job_name=args.job, error_chars=args.error_chars
        )
    except GitHubError as exc:
        print(f"::warning::freeze alert: the failed step could not be read ({exc})")
        failure = Failure("", f"the failed step could not be read ({exc})")
    payload = render(args.night, args.job, failure, args.run_url, alert_colour=args.alert_colour)
    try:
        args.slack_out.write_text(json.dumps(payload), encoding="utf-8")
    except OSError as exc:
        print(f"::error::freeze alert: cannot write {args.slack_out} ({type(exc).__name__})")
        return EXIT_ERROR
    print(payload["text"])
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
