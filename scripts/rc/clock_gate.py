#!/usr/bin/env python3
"""The clock rule of the nightly RC chain: does this scheduled run do tonight's step?

GitHub delays scheduled runs and drops some, most around the full hour, so every clock step
of the chain (baseline, freeze, watchdog) has several crons spread over its window and lets
each run through this gate. A run does the step only when

  * Prague time is inside the step's window (`--window HH:MM-HH:MM`, both minutes included;
    a window may cross midnight), and
  * no earlier run of the step's workflow (`--workflow`) in this repository did the work for
    tonight. "Did the work" is the rule in nights.py, the same one the watchdog and the
    semaphore apply through runs.py: the run concluded success and a job other than the
    clock gate concluded success. An earlier run that has not finished yet also holds the
    step back, so two runs never do it at once; the next cron checks again.

Writes `night=YYYY-MM-DD` and `run=true|false` to $GITHUB_OUTPUT and one line saying why to
the job summary. When GitHub cannot be read the gate fails with exit 2 and writes no output:
an unknown state never lets a run through. Needs GH_TOKEN (Actions read) and the variables
every Actions job has; `--now` replaces the clock, for a rehearsal.
"""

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
EXIT_ERROR = 2

# The chain's definition of a night and of its gate job, the same values rc_chain.yaml
# (gate_jobs) and the watchdog's --tz / --night-offset-hours carry. The workflows call this
# gate with only --window and --workflow, so it holds them itself.
NIGHT_TZ = ZoneInfo("Europe/Prague")
NIGHT_OFFSET_HOURS = 3
GATE_JOBS = ("Clock gate",)
# Seconds per GitHub request; the gate job's own timeout bounds the whole run.
GITHUB_TIMEOUT_S = 30.0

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


def decide(
    github: GitHub,
    *,
    repo: str,
    workflow: str,
    window: Window,
    now: datetime,
    current_run_id: int,
) -> Decision:
    local = now.astimezone(NIGHT_TZ)
    night = night_at(now, NIGHT_TZ, NIGHT_OFFSET_HOURS)
    clock = f"Prague time {local:%Y-%m-%d %H:%M %Z}"
    if not window.contains(local.time()):
        return Decision(night, False, f"{clock} is outside the window {window}; night {night} is not touched")

    # From the start of the night before: a run dispatched by hand ahead of time, named for
    # tonight, still counts; night_of_run drops everything that belongs to another night.
    since = night_start(night - timedelta(days=1), NIGHT_TZ, NIGHT_OFFSET_HOURS).strftime("%Y-%m-%dT%H:%M:%SZ")
    runs = github.pages(
        f"/repos/{repo}/actions/workflows/{urllib.parse.quote(workflow)}/runs",
        "workflow_runs",
        {"created": f">={since}", "exclude_pull_requests": "true"},
    )
    for run in sorted(runs, key=lambda item: int(item["id"])):
        run_id = int(run["id"])
        if run_id == current_run_id or night_of_run(run, NIGHT_TZ, NIGHT_OFFSET_HOURS) != night:
            continue
        url = str(run.get("html_url") or run_id)
        if run.get("status") == "completed":
            if run.get("conclusion") != "success":
                continue
            jobs = github.pages(f"/repos/{repo}/actions/runs/{run_id}/jobs", "jobs", {})
            if did_work(run, jobs, GATE_JOBS):
                return Decision(night, False, f"{workflow} already did the work for night {night} in {url}")
        elif run_id < current_run_id:
            return Decision(
                night,
                False,
                f"an earlier run of {workflow} for night {night} is still {run.get('status')} ({url}); "
                "the next scheduled run checks again",
            )
    return Decision(
        night,
        True,
        f"{clock} is inside the window {window} and no earlier run of {workflow} did the work for night {night}",
    )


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
    parser.add_argument("--window", required=True, help="the Prague window, HH:MM-HH:MM, both minutes included")
    parser.add_argument("--workflow", required=True, help="the workflow file of the step, e.g. rc-freeze.yml")
    parser.add_argument("--now", help="ISO 8601 time with offset to use instead of the clock")
    args = parser.parse_args(argv)
    try:
        window = parse_window(args.window)
        if not WORKFLOW_RE.match(args.workflow):
            raise GateError(f"workflow {args.workflow!r} must be a workflow file name such as rc-freeze.yml")
        now = parse_now(args.now) if args.now else datetime.now(UTC)
        values = _environment(os.environ if env is None else env)
        github = GitHub(values["GITHUB_API_URL"], values["GH_TOKEN"], GITHUB_TIMEOUT_S)
        decision = decide(
            github,
            repo=values["GITHUB_REPOSITORY"],
            workflow=args.workflow,
            window=window,
            now=now,
            current_run_id=int(values["GITHUB_RUN_ID"]),
        )
    except (GateError, GitHubError, KeyError, ValueError) as exc:
        detail = str(exc) if isinstance(exc, (GateError, GitHubError)) else f"unexpected answer ({type(exc).__name__})"
        print(f"::error::clock gate: {detail}; this run does not do the step")
        return EXIT_ERROR
    outcome = "true" if decision.run else "false"
    with Path(values["GITHUB_OUTPUT"]).open("a", encoding="utf-8") as handle:
        handle.write(f"night={decision.night.isoformat()}\nrun={outcome}\n")
    with Path(values["GITHUB_STEP_SUMMARY"]).open("a", encoding="utf-8") as handle:
        handle.write(f"Clock gate: run={outcome}, because {decision.reason}.\n")
    print(f"night={decision.night.isoformat()} run={outcome}: {decision.reason}")
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
