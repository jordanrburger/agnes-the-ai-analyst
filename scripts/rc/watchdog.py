#!/usr/bin/env python3

from __future__ import annotations

import argparse
import dataclasses
import importlib.util
import json
import os
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from http import HTTPStatus
from pathlib import Path
from types import ModuleType
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

EXIT_OK = 0
EXIT_ERROR = 2

OK = "ok"
FAILED = "failed"
RUNNING = "running"
MISSING = "missing"
GATED = "gated"
UNREADABLE = "unreadable"


def _load(name: str, filename: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, Path(__file__).with_name(filename))
    if spec is None or spec.loader is None:
        raise ImportError(f"{filename} not found next to watchdog.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


runs = _load("rc_watchdog_runs", "runs.py")
gh_api = _load("rc_watchdog_gh_api", "gh_api.py")
slack = _load("rc_watchdog_slack_message", "slack_message.py")

Fetched = list["runs.RunInfo"] | str


@dataclass(frozen=True)
class StepState:
    step: runs.Step
    repo: str
    status: str
    run: runs.RunInfo | None = None
    detail: str = ""
    failures: tuple[runs.RunInfo, ...] = ()
    gated: int = 0


@dataclass(frozen=True)
class Report:
    night: str
    baseline: StepState
    chain: list[StepState]
    stop: StepState | None
    semaphore: StepState | None = None

    @property
    def alert(self) -> bool:
        return self.stop is not None or self.baseline.status != OK


def state_of(
    step: runs.Step, repo: str, fetched: Fetched, not_before: datetime | None, *, earliest: bool = False
) -> StepState:
    if isinstance(fetched, str):
        return StepState(step, repo, UNREADABLE, detail=fetched)
    relevant = [run for run in fetched if not_before is None or run.created_at >= not_before]
    if earliest:
        worked = min((run for run in relevant if run.worked), key=lambda run: run.created_at, default=None)
    else:
        worked = runs.newest_worked(relevant)
    if worked is not None:
        return StepState(step, repo, OK, worked)
    if not relevant:
        return StepState(step, repo, MISSING)
    newest = max(relevant, key=lambda run: run.created_at)
    if newest.status != "completed":
        return StepState(step, repo, RUNNING, newest)
    failures = tuple(sorted((run for run in relevant if run.failed), key=lambda run: run.created_at, reverse=True))
    if failures:
        return StepState(step, repo, FAILED, failures[0], failures=failures)
    if all(run.gate_only for run in relevant):
        return StepState(step, repo, GATED, newest, gated=len(relevant))
    return StepState(step, repo, FAILED, newest)


def walk(
    steps: Sequence[runs.Step], repos: Mapping[str, str], fetched: Mapping[str, Fetched]
) -> tuple[list[StepState], StepState | None]:
    states: list[StepState] = []
    not_before: datetime | None = None
    for step in steps:
        state = state_of(step, repos[step.repo], fetched[step.id], not_before, earliest=True)
        states.append(state)
        if state.status == OK:
            not_before = state.run.created_at
            continue
        if step.optional and state.status == MISSING:
            continue
        return states, state
    return states, None


def describe(state: StepState, workflow_url: str) -> str:
    step = state.step
    where = f"{step.workflow} in {state.repo}"
    if state.status == OK:
        return f"{step.id}: done ({state.run.url})"
    if state.status == UNREADABLE:
        return f"{step.id}: could not be read ({state.detail})"
    if state.status == MISSING:
        return f"{step.id}: no run of {where} for tonight ({workflow_url})"
    if state.status == RUNNING:
        return f"{step.id}: the run is still {state.run.status} ({state.run.url})"
    if state.status == GATED:
        noun = "run" if state.gated == 1 else "runs"
        return (
            f"{step.id}: no run inside the window happened; {state.gated} {noun} of {where} tonight "
            f"stopped at the clock gate (latest: {state.run.url})"
        )
    if state.failures:
        return describe_failures(state)
    if step.job_step is not None:
        return (
            f"{step.id}: the run ended {state.run.conclusion or 'without a conclusion'} before the step "
            f"'{step.job_step}' of its job '{step.job}' succeeded ({state.run.url})"
        )
    if step.job is not None and state.run.conclusion == "success":
        return f"{step.id}: the run finished, but its job '{step.job}' did not succeed ({state.run.url})"
    if state.run.conclusion == "success":
        return f"{step.id}: the run only passed its clock gate and did no work ({state.run.url})"
    return f"{step.id}: the run ended {state.run.conclusion or 'without a conclusion'} ({state.run.url})"


def _location(run: runs.RunInfo) -> str:
    if run.failed_step and run.failed_job:
        return f" on '{run.failed_step}' in job '{run.failed_job}'"
    if run.failed_job:
        return f" in job '{run.failed_job}'"
    return ""


def _ended(run: runs.RunInfo) -> str:
    return "failed" if run.conclusion == "failure" else f"ended {run.conclusion}"


def _runs(count: int) -> str:
    return "run" if count == 1 else "runs"


def describe_failures(state: StepState) -> str:
    failures = state.failures
    groups: dict[tuple[str, str, str], int] = {}
    for run in failures:
        key = (_ended(run), _location(run), run.error)
        groups[key] = groups.get(key, 0) + 1
    if len(groups) == 1:
        (ended, at, error), _ = next(iter(groups.items()))
        cause = f"{ended}{at}: {error}" if error else f"{ended}{at}"
    else:
        cause = "failed: " + "; ".join(
            f"{count} {_runs(count)} {ended}{at}: {error}" if error else f"{count} {_runs(count)} {ended}{at}"
            for (ended, at, error), count in groups.items()
        )
    missed = f"{state.step.missed}: " if state.step.missed else ""
    if len(failures) == 1:
        return f"{state.step.id}: {missed}{cause} ({failures[0].url})"
    where = "in the window" if all(run.in_window for run in failures) else "tonight"
    return f"{state.step.id}: {missed}{cause} ({len(failures)} runs {where}, latest: {failures[0].url})"


def described(state: StepState, workflow_url: str) -> list[str]:
    line = describe(state, workflow_url)
    if len(state.failures) < 2:
        return [line]
    return [line, *(f"{state.step.id} run: {_ended(run)}{_location(run)} ({run.url})" for run in state.failures)]


def lines(report: Report, workflow_urls: Mapping[str, str]) -> list[str]:
    out: list[str] = []
    if report.stop is not None:
        out.append(f"The chain stopped at {report.stop.step.id}.")
    if report.baseline.status != OK:
        out.append("No successful rc-baseline run tonight.")
    if not out:
        out.append("Tonight's semaphore and baseline both arrived.")
    for state in (report.baseline, *report.chain):
        if state.status == OK or (state.step.optional and state.status == MISSING and state is not report.stop):
            continue
        out.extend(described(state, workflow_urls[state.step.id]))
    skipped = [
        state.step.id
        for state in report.chain
        if state.step.optional and state.status == MISSING and state is not report.stop
    ]
    if skipped and report.stop is not None:
        out.append(
            f"No {', '.join(skipped)} run tonight either: on a night with no merge the cut starts the night run itself."
        )
    if report.stop is not None and report.semaphore is not None and report.semaphore.status == OK:
        out.append(
            f"A semaphore did arrive, from a {report.semaphore.step.id} run the chain did not start "
            f"({report.semaphore.run.url})."
        )
    return out


def headline(report: Report) -> str:
    if report.stop is not None:
        return "the chain did not finish"
    if report.baseline.status != OK:
        return "no baseline"
    return "all arrived"


def render_summary(report: Report, workflow_urls: Mapping[str, str], run_url: str) -> str:
    body = lines(report, workflow_urls)
    title = f"## RC watchdog {report.night}: {headline(report)}"
    return "\n".join([title, "", body[0], "", *[f"- {line}" for line in body[1:]], "", f"Run: {run_url}"]) + "\n"


def render_slack(
    report: Report, workflow_urls: Mapping[str, str], run_url: str, *, alert_colour: str
) -> dict[str, object]:
    body = lines(report, workflow_urls)
    prefix = f"{slack.ALERT_EMOJI} " if report.alert else ""
    headline = slack.escape(f"{prefix}RC watchdog {report.night}: {body[0]}")
    body_sections = bounded_sections([f"• {slack.escape(line)}" for line in body[1:]])
    room = slack.BLOCK_LIMIT - 1
    if len(body_sections) > room:
        hidden = len(body_sections) - room + 1
        body_sections = [*body_sections[: room - 1], f"… {hidden} more sections in the watchdog run's summary"]
    sections = [*body_sections, slack.link(run_url, "watchdog run")]
    return slack.message(headline, sections, colour=alert_colour if report.alert else None)


def bounded_sections(bullets: Sequence[str]) -> list[str]:
    sections: list[str] = []
    current = ""
    for bullet in bullets:
        joined = f"{current}\n{bullet}" if current else bullet
        if current and len(joined) > slack.SECTION_LIMIT:
            sections.append(current)
            joined = bullet
        current = joined
    if current:
        sections.append(current)
    return sections


def failure_text(github: runs.GitHub, repo: str, job_id: int, error_chars: int) -> str:
    try:
        return gh_api.error_line(github.job_annotations(repo, job_id), error_chars)
    except runs.GitHubError as exc:
        if exc.status != HTTPStatus.FORBIDDEN:
            raise
    error = gh_api.log_error_line(github.job_log(repo, job_id), error_chars)
    if not error:
        raise runs.RunsError(f"the log of job {job_id} holds no ##[error] line")
    return error


def with_errors(github: runs.GitHub, repo: str, fetched: Fetched, error_chars: int) -> Fetched:
    if isinstance(fetched, str):
        return fetched
    out: list[runs.RunInfo] = []
    for run in fetched:
        if run.failed and run.failed_job_id:
            try:
                error = failure_text(github, repo, run.failed_job_id, error_chars)
            except runs.RunsError as exc:
                error = f"(the error text could not be read: {exc})"
            run = dataclasses.replace(run, error=error)
        out.append(run)
    return out


def fetch(
    github: runs.GitHub,
    *,
    repo: str,
    step: runs.Step,
    gate_jobs: Sequence[str],
    night: date,
    tz: ZoneInfo,
    offset_hours: int,
) -> Fetched:
    try:
        return runs.night_runs(
            github, repo=repo, step=step, gate_jobs=gate_jobs, night=night, tz=tz, offset_hours=offset_hours
        )
    except runs.GitHubError as exc:
        if exc.status == 404:
            return f"the workflow {step.workflow} does not exist in {repo}"
        return f"GitHub answered {exc.status} for {repo}; check the token that reads it"
    except runs.RunsError as exc:
        return str(exc)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Check that tonight's chain reached a semaphore and that the baseline ran. Writes the job "
            "summary and the Slack message, and alert=true|false to $GITHUB_OUTPUT."
        )
    )
    parser.add_argument("--chain", required=True, type=Path, help="rc_chain.yaml")
    parser.add_argument("--night", required=True, help="YYYY-MM-DD")
    parser.add_argument("--tz", required=True)
    parser.add_argument("--night-offset-hours", required=True, type=int)
    parser.add_argument("--agnes-repo", required=True)
    parser.add_argument("--fleet-repo", required=True)
    parser.add_argument("--api-url", required=True)
    parser.add_argument("--server-url", required=True, help="$GITHUB_SERVER_URL, for links to workflows")
    parser.add_argument("--agnes-token-env", required=True)
    parser.add_argument("--fleet-token-env", required=True)
    parser.add_argument("--timeout-s", required=True, type=float)
    parser.add_argument("--error-chars", required=True, type=int, help="the longest error line to quote per failure")
    parser.add_argument("--run-url", required=True, help="this watchdog run")
    parser.add_argument("--alert-colour", required=True, type=slack.hex_colour, help="#RRGGBB bar of an alert")
    parser.add_argument("--summary-out", required=True, type=Path)
    parser.add_argument("--slack-out", required=True, type=Path)
    args = parser.parse_args(argv)
    try:
        chain = runs.load_chain(args.chain)
        tz = ZoneInfo(args.tz)
        night = date.fromisoformat(args.night)
        repos = {"agnes": args.agnes_repo, "fleet": args.fleet_repo}
        clients = {}
        for key, env in (("agnes", args.agnes_token_env), ("fleet", args.fleet_token_env)):
            token = os.environ.get(env, "").strip()
            if not token:
                raise runs.RunsError(f"the environment variable {env} holds no token")
            clients[key] = runs.GitHub(args.api_url, token, args.timeout_s)
    except (runs.RunsError, ZoneInfoNotFoundError, ValueError) as exc:
        print(f"::error::watchdog: {exc}")
        return EXIT_ERROR
    fetched: dict[str, Fetched] = {}
    for step in (chain.baseline, *chain.steps):
        fetched[step.id] = with_errors(
            clients[step.repo],
            repos[step.repo],
            fetch(
                clients[step.repo],
                repo=repos[step.repo],
                step=step,
                gate_jobs=chain.gate_jobs,
                night=night,
                tz=tz,
                offset_hours=args.night_offset_hours,
            ),
            args.error_chars,
        )
    states, stop = walk(chain.steps, repos, fetched)
    last = chain.steps[-1]
    report = Report(
        night=args.night,
        baseline=state_of(chain.baseline, repos[chain.baseline.repo], fetched[chain.baseline.id], None),
        chain=states,
        stop=stop,
        semaphore=state_of(last, repos[last.repo], fetched[last.id], None),
    )
    workflow_urls = {
        step.id: f"{args.server_url.rstrip('/')}/{repos[step.repo]}/actions/workflows/{step.workflow}"
        for step in (chain.baseline, *chain.steps)
    }
    try:
        args.summary_out.write_text(render_summary(report, workflow_urls, args.run_url), encoding="utf-8")
        args.slack_out.write_text(
            json.dumps(render_slack(report, workflow_urls, args.run_url, alert_colour=args.alert_colour)),
            encoding="utf-8",
        )
    except OSError as exc:
        print(f"::error::watchdog: cannot write an output ({type(exc).__name__})")
        return EXIT_ERROR
    output = os.environ.get("GITHUB_OUTPUT")
    if output:
        with Path(output).open("a", encoding="utf-8") as handle:
            handle.write(f"alert={'true' if report.alert else 'false'}\n")
    print(f"watchdog: alert={'true' if report.alert else 'false'}")
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
