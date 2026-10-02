#!/usr/bin/env python3

from __future__ import annotations

import argparse
import os
import re
import sys
import urllib.parse
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from gh_api import GitHub, GitHubError
from nights import did_work, night_at, night_of_run, night_start

EXIT_OK = 0
EXIT_REFUSED = 1
EXIT_ERROR = 2

NIGHT_TZ = ZoneInfo("Europe/Prague")
NIGHT_OFFSET_HOURS = 3
GATE_JOBS = ("Clock gate",)
GITHUB_REQUEST_TIMEOUT_S = 30.0

REQUIRED_ENV = (
    "GH_TOKEN",
    "GITHUB_API_URL",
    "GITHUB_REPOSITORY",
    "GITHUB_RUN_ID",
    "GITHUB_OUTPUT",
    "GITHUB_STEP_SUMMARY",
)
WINDOW_RE = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)-([01]\d|2[0-3]):([0-5]\d)$")
WORKFLOW_RE = re.compile(r"^[A-Za-z0-9_.-]+\.ya?ml$")
NIGHT_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


class GateError(Exception):
    pass


@dataclass(frozen=True)
class Window:
    start: time
    end: time

    def contains(self, moment: time) -> bool:
        minute = moment.replace(second=0, microsecond=0, tzinfo=None)
        if self.start <= self.end:
            return self.start <= minute <= self.end
        return minute >= self.start or minute <= self.end

    def __str__(self) -> str:
        return f"{self.start:%H:%M}-{self.end:%H:%M}"


@dataclass(frozen=True)
class Decision:
    night: date
    run: bool
    reason: str


def parse_window(text: str) -> Window:
    match = WINDOW_RE.match(text)
    if not match:
        raise GateError(f"window {text!r} must be HH:MM-HH:MM")
    hours_start, minutes_start, hours_end, minutes_end = (int(part) for part in match.groups())
    window = Window(time(hours_start, minutes_start), time(hours_end, minutes_end))
    if window.start == window.end:
        raise GateError(f"window {text!r} is a single minute; give its first and last minute")
    return window


def parse_now(text: str) -> datetime:
    try:
        moment = datetime.fromisoformat(text)
    except ValueError as exc:
        raise GateError(f"--now {text!r} is not an ISO 8601 time") from exc
    if moment.tzinfo is None:
        raise GateError(f"--now {text!r} needs a UTC offset, e.g. 2026-10-02T00:33:00+02:00")
    return moment


def parse_night(text: str) -> date:
    if not NIGHT_RE.match(text):
        raise GateError(f"--night {text!r} must be a YYYY-MM-DD date")
    try:
        return date.fromisoformat(text)
    except ValueError as exc:
        raise GateError(f"--night {text!r} is not a calendar date") from exc


def done_elsewhere(
    github: GitHub,
    *,
    repo: str,
    workflow: str,
    night: date,
    current_run_id: int,
    work_jobs: Sequence[str] = (),
    work_step: str | None = None,
) -> str | None:
    start_of_night_before = night_start(night - timedelta(days=1), NIGHT_TZ, NIGHT_OFFSET_HOURS).strftime(
        "%Y-%m-%dT%H:%M:%SZ"
    )
    runs = github.pages(
        f"/repos/{repo}/actions/workflows/{urllib.parse.quote(workflow)}/runs",
        "workflow_runs",
        {"created": f">={start_of_night_before}", "exclude_pull_requests": "true"},
    )
    for run in sorted(runs, key=lambda item: int(item["id"])):
        run_id = int(run["id"])
        if run_id == current_run_id or night_of_run(run, NIGHT_TZ, NIGHT_OFFSET_HOURS) != night:
            continue
        url = str(run.get("html_url") or run_id)
        if run.get("status") == "completed":
            if not work_jobs and run.get("conclusion") != "success":
                continue
            jobs = github.pages(f"/repos/{repo}/actions/runs/{run_id}/jobs", "jobs", {})
            if work_jobs:
                worked = any(did_work(run, jobs, GATE_JOBS, job=job, step=work_step) for job in work_jobs)
            else:
                worked = did_work(run, jobs, GATE_JOBS)
            if worked:
                return f"{workflow} already did the work for night {night} in {url}"
        elif run_id < current_run_id:
            return (
                f"an earlier run of {workflow} for night {night} is still {run.get('status')} ({url}); "
                "the next scheduled run checks again"
            )
    return None


def decide(
    github: GitHub,
    *,
    repo: str,
    workflow: str,
    window: Window,
    now: datetime,
    current_run_id: int,
    work_jobs: Sequence[str] = (),
    work_step: str | None = None,
) -> Decision:
    local = now.astimezone(NIGHT_TZ)
    night = night_at(now, NIGHT_TZ, NIGHT_OFFSET_HOURS)
    clock = f"Prague time {local:%Y-%m-%d %H:%M %Z}"
    if not window.contains(local.time()):
        return Decision(night, False, f"{clock} is outside the window {window}; night {night} is not touched")
    reason = done_elsewhere(
        github,
        repo=repo,
        workflow=workflow,
        night=night,
        current_run_id=current_run_id,
        work_jobs=work_jobs,
        work_step=work_step,
    )
    if reason is not None:
        return Decision(night, False, reason)
    return Decision(
        night,
        True,
        f"{clock} is inside the window {window} and no earlier run of {workflow} on any branch "
        f"did the work for night {night}",
    )


def decide_night(
    github: GitHub,
    *,
    repo: str,
    workflow: str,
    night: date,
    current_run_id: int,
    work_jobs: Sequence[str] = (),
    work_step: str | None = None,
) -> Decision:
    reason = done_elsewhere(
        github,
        repo=repo,
        workflow=workflow,
        night=night,
        current_run_id=current_run_id,
        work_jobs=work_jobs,
        work_step=work_step,
    )
    if reason is not None:
        return Decision(night, False, reason)
    return Decision(night, True, f"no earlier run of {workflow} on any branch did the work for night {night}")


def _environment(env: Mapping[str, str]) -> dict[str, str]:
    missing = [name for name in REQUIRED_ENV if not env.get(name, "").strip()]
    if missing:
        raise GateError(f"the environment has no {', '.join(missing)}")
    values = {name: env[name].strip() for name in REQUIRED_ENV}
    if not values["GITHUB_RUN_ID"].isdigit():
        raise GateError("GITHUB_RUN_ID is not a run id")
    return values


def main(argv: Sequence[str] | None = None, env: Mapping[str, str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Write night= and run= for a clock-gated step of the nightly RC chain."
    )
    when = parser.add_mutually_exclusive_group(required=True)
    when.add_argument("--window", help="the Prague window, HH:MM-HH:MM, both minutes included")
    when.add_argument(
        "--night",
        help="YYYY-MM-DD: skip the clock and refuse (exit 1) when an earlier run already did this night's work",
    )
    parser.add_argument("--workflow", required=True, help="the workflow file of the step, e.g. rc-freeze.yml")
    parser.add_argument("--now", help="ISO 8601 time with offset to use instead of the clock")
    parser.add_argument(
        "--work-job",
        action="append",
        default=[],
        help="the job that does the step, repeatable for each name it has had; a run counts once one of them "
        "succeeded, even if a later job failed the run",
    )
    parser.add_argument(
        "--work-step",
        help="with --work-job: a run counts once this step of such a job succeeded, even if the job failed later",
    )
    args = parser.parse_args(argv)
    try:
        night = parse_night(args.night) if args.night is not None else None
        if night is not None and args.now is not None:
            raise GateError("--now has no meaning with --night")
        if not WORKFLOW_RE.match(args.workflow):
            raise GateError(f"workflow {args.workflow!r} must be a workflow file name such as rc-freeze.yml")
        if any(not job.strip() for job in args.work_job):
            raise GateError("--work-job must name a job")
        if args.work_step is not None and (not args.work_job or not args.work_step.strip()):
            raise GateError("--work-step must name a step and needs --work-job")
        values = _environment(os.environ if env is None else env)
        github = GitHub(values["GITHUB_API_URL"], values["GH_TOKEN"], GITHUB_REQUEST_TIMEOUT_S)
        repo = values["GITHUB_REPOSITORY"]
        current_run_id = int(values["GITHUB_RUN_ID"])
        work_jobs = tuple(args.work_job)
        if night is not None:
            decision = decide_night(
                github,
                repo=repo,
                workflow=args.workflow,
                night=night,
                current_run_id=current_run_id,
                work_jobs=work_jobs,
                work_step=args.work_step,
            )
        else:
            window = parse_window(args.window)
            now = parse_now(args.now) if args.now else datetime.now(UTC)
            decision = decide(
                github,
                repo=repo,
                workflow=args.workflow,
                window=window,
                now=now,
                current_run_id=current_run_id,
                work_jobs=work_jobs,
                work_step=args.work_step,
            )
    except (GateError, GitHubError, KeyError, ValueError) as exc:
        detail = str(exc) if isinstance(exc, (GateError, GitHubError)) else f"unexpected answer ({type(exc).__name__})"
        print(f"::error::clock gate: {detail}; this run does not do the step")
        return EXIT_ERROR
    if night is not None and not decision.run:
        print(f"::error::clock gate: refused, because {decision.reason}; this run does not do the step")
        return EXIT_REFUSED
    outcome = "true" if decision.run else "false"
    with Path(values["GITHUB_OUTPUT"]).open("a", encoding="utf-8") as handle:
        handle.write(f"night={decision.night.isoformat()}\nrun={outcome}\n")
    with Path(values["GITHUB_STEP_SUMMARY"]).open("a", encoding="utf-8") as handle:
        handle.write(f"Clock gate: run={outcome}, because {decision.reason}.\n")
    print(f"night={decision.night.isoformat()} run={outcome}: {decision.reason}")
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
