#!/usr/bin/env python3

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import yaml

EXIT_OK = 0
EXIT_ERROR = 2
NIGHT_IN_NAME = re.compile(r"\bnight=(\d{4}-\d{2}-\d{2})\b")
REPO_KEYS = ("agnes", "fleet")
PER_PAGE = 100
MAX_LOG_BYTES = 8 * 1024 * 1024
LOG_HOST_SUFFIXES = (".blob.core.windows.net", ".actions.githubusercontent.com")
REDIRECT_STATUSES = (301, 302, 303, 307, 308)
FAILED_CONCLUSIONS = ("failure", "cancelled", "timed_out", "startup_failure")


class RunsError(Exception):
    pass


class GitHubError(RunsError):
    def __init__(self, status: int, path: str) -> None:
        super().__init__(f"GitHub answered {status} for {path}")
        self.status = status
        self.path = path


@dataclass(frozen=True)
class Step:
    id: str
    repo: str
    workflow: str
    job: str | None = None
    job_step: str | None = None
    event: str | None = None
    optional: bool = False
    missed: str | None = None


@dataclass(frozen=True)
class Chain:
    gate_jobs: tuple[str, ...]
    baseline: Step
    steps: tuple[Step, ...]

    def step(self, step_id: str) -> Step:
        for step in (self.baseline, *self.steps):
            if step.id == step_id:
                return step
        raise RunsError(f"the chain has no step {step_id!r}")


@dataclass(frozen=True)
class RunInfo:
    id: int
    url: str
    created_at: datetime
    status: str
    conclusion: str
    night: date
    event: str
    worked: bool
    in_window: bool = False
    gate_only: bool = False
    failed_job: str = ""
    failed_step: str = ""
    failed_job_id: int = 0
    error: str = ""

    @property
    def failed(self) -> bool:
        return self.status == "completed" and self.conclusion in FAILED_CONCLUSIONS


def parse_time(text: str) -> datetime:
    return datetime.fromisoformat(text)


def night_at(moment: datetime, tz: ZoneInfo, offset_hours: int) -> date:
    return (moment.astimezone(UTC) + timedelta(hours=offset_hours)).astimezone(tz).date()


def night_start(night: date, tz: ZoneInfo, offset_hours: int) -> datetime:
    return datetime.combine(night, time(0, 0), tzinfo=tz).astimezone(UTC) - timedelta(hours=offset_hours)


def night_of_run(run: dict[str, Any], tz: ZoneInfo, offset_hours: int) -> date:
    match = NIGHT_IN_NAME.search(str(run.get("display_title") or ""))
    if match:
        try:
            return date.fromisoformat(match.group(1))
        except ValueError:
            pass
    return night_at(parse_time(str(run["created_at"])), tz, offset_hours)


def _step(data: Any, where: str) -> Step:
    if not isinstance(data, dict):
        raise RunsError(f"{where} must be a mapping")
    for key in ("id", "repo", "workflow"):
        if not isinstance(data.get(key), str) or not data[key]:
            raise RunsError(f"{where} needs a string {key!r}")
    if data["repo"] not in REPO_KEYS:
        raise RunsError(f"{where}: repo must be one of {', '.join(REPO_KEYS)}")
    for key in ("job", "event"):
        if data.get(key) is not None and not isinstance(data[key], str):
            raise RunsError(f"{where}: {key!r} must be a string")
    if data.get("missed") is not None and (not isinstance(data["missed"], str) or not data["missed"].strip()):
        raise RunsError(f"{where}: 'missed' must be a non-empty string")
    if data.get("job_step") is not None:
        if not isinstance(data["job_step"], str) or not data["job_step"]:
            raise RunsError(f"{where}: 'job_step' must be a non-empty string")
        if data.get("job") is None:
            raise RunsError(f"{where}: 'job_step' is matched only inside a named 'job'")
    if not isinstance(data.get("optional", False), bool):
        raise RunsError(f"{where}: 'optional' must be true or false")
    return Step(
        id=data["id"],
        repo=data["repo"],
        workflow=data["workflow"],
        job=data.get("job"),
        job_step=data.get("job_step"),
        event=data.get("event"),
        optional=data.get("optional", False),
        missed=data.get("missed"),
    )


def load_chain(path: Path) -> Chain:
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise RunsError(f"{path}: unreadable ({type(exc).__name__})") from exc
    except yaml.YAMLError as exc:
        raise RunsError(f"{path}: not valid YAML") from exc
    if not isinstance(data, dict):
        raise RunsError(f"{path}: must be a mapping")
    gate_jobs = data.get("gate_jobs")
    if not isinstance(gate_jobs, list) or not all(isinstance(name, str) for name in gate_jobs):
        raise RunsError(f"{path}: gate_jobs must be a list of job names")
    steps = data.get("chain")
    if not isinstance(steps, list) or not steps:
        raise RunsError(f"{path}: chain must be a non-empty list of steps")
    chain = Chain(
        gate_jobs=tuple(gate_jobs),
        baseline=_step(data.get("baseline"), f"{path}: baseline"),
        steps=tuple(_step(step, f"{path}: chain[{i}]") for i, step in enumerate(steps)),
    )
    if chain.steps[-1].optional:
        raise RunsError(f"{path}: the last chain step cannot be optional")
    return chain


def needs_jobs(run: dict[str, Any], step: Step) -> bool:
    return run.get("status") == "completed" and (step.job is not None or run.get("conclusion") == "success")


def did_work(run: dict[str, Any], jobs: Sequence[dict[str, Any]], step: Step, gate_jobs: Sequence[str]) -> bool:
    if not needs_jobs(run, step):
        return False
    if step.job is not None and step.job_step is not None:
        return any(
            job.get("name") == step.job
            and any(
                entry.get("name") == step.job_step and entry.get("conclusion") == "success"
                for entry in job.get("steps") or []
            )
            for job in jobs
        )
    if step.job is not None:
        return any(job.get("name") == step.job and job.get("conclusion") == "success" for job in jobs)
    return any(job.get("name") not in gate_jobs and job.get("conclusion") == "success" for job in jobs)


@dataclass(frozen=True)
class JobsView:
    in_window: bool
    gate_only: bool
    failed_job: str
    failed_step: str
    failed_job_id: int = 0


def view_jobs(jobs: Sequence[dict[str, Any]], gate_jobs: Sequence[str]) -> JobsView:
    gated = any(job.get("name") in gate_jobs for job in jobs)
    work = [job for job in jobs if job.get("name") not in gate_jobs]
    failed = next((job for job in jobs if job.get("conclusion") in FAILED_CONCLUSIONS), None)
    failed_step = ""
    if failed is not None:
        failed_step = next(
            (
                str(entry.get("name") or "")
                for entry in failed.get("steps") or []
                if entry.get("conclusion") in FAILED_CONCLUSIONS
            ),
            "",
        )
    return JobsView(
        in_window=gated and any(job.get("conclusion") not in (None, "skipped") for job in work),
        gate_only=gated and failed is None and all(job.get("conclusion") == "skipped" for job in work),
        failed_job=str(failed.get("name") or "") if failed is not None else "",
        failed_step=failed_step,
        failed_job_id=int(failed.get("id") or 0) if failed is not None else 0,
    )


def absent_without_job(step: Step) -> bool:
    return step.optional and step.job is not None


Opener = Callable[[urllib.request.Request, float], Any]


def _open(request: urllib.request.Request, timeout_s: float) -> Any:
    return urllib.request.urlopen(request, timeout=timeout_s)


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args: Any, **kwargs: Any) -> None:
        return None


def _open_without_redirect(request: urllib.request.Request, timeout_s: float) -> Any:
    return urllib.request.build_opener(_NoRedirect).open(request, timeout=timeout_s)


class GitHub:
    def __init__(
        self,
        api_url: str,
        token: str,
        timeout_s: float,
        opener: Opener = _open,
        redirectless: Opener = _open_without_redirect,
    ) -> None:
        if not api_url.startswith("https://"):
            raise RunsError("the GitHub API URL must be an https:// URL")
        self._api = api_url.rstrip("/")
        self._token = token
        self._timeout_s = timeout_s
        self._open = opener
        self._redirectless = redirectless

    def _headers(self) -> dict[str, str]:
        return {
            "Accept": "application/vnd.github+json",
            "Authorization": f"Bearer {self._token}",
            "X-GitHub-Api-Version": "2022-11-28",
        }

    def get(self, path: str, params: dict[str, str | int] | None = None) -> dict[str, Any]:
        data = self._read(path, params)
        if not isinstance(data, dict):
            raise RunsError(f"GitHub answered a non-object for {path}")
        return data

    def _read(self, path: str, params: dict[str, str | int] | None) -> Any:
        query = f"?{urllib.parse.urlencode(params)}" if params else ""
        request = urllib.request.Request(f"{self._api}{path}{query}", headers=self._headers())
        try:
            with self._open(request, self._timeout_s) as response:
                data = json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            raise GitHubError(exc.code, path) from None
        except (urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
            raise RunsError(f"GitHub could not be read for {path} ({type(exc).__name__})") from None
        return data

    def get_list(self, path: str, params: dict[str, str | int] | None = None) -> list[dict[str, Any]]:
        data = self._read(path, params)
        if not isinstance(data, list) or not all(isinstance(item, dict) for item in data):
            raise RunsError(f"GitHub answered no list of objects for {path}")
        return data

    def _pages(self, path: str, key: str, params: dict[str, str | int]) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        page = 1
        while True:
            data = self.get(path, {**params, "per_page": PER_PAGE, "page": page})
            batch = data.get(key) or []
            items.extend(batch)
            if len(batch) < PER_PAGE:
                return items
            page += 1

    def workflow_runs(self, repo: str, workflow: str, since: datetime) -> list[dict[str, Any]]:
        created = since.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
        return self._pages(
            f"/repos/{repo}/actions/workflows/{urllib.parse.quote(workflow)}/runs",
            "workflow_runs",
            {"created": f">={created}"},
        )

    def run_jobs(self, repo: str, run_id: int) -> list[dict[str, Any]]:
        return self._pages(f"/repos/{repo}/actions/runs/{run_id}/jobs", "jobs", {})

    def job_annotations(self, repo: str, job_id: int) -> list[dict[str, Any]]:
        return self.get_list(f"/repos/{repo}/check-runs/{job_id}/annotations", {"per_page": PER_PAGE})

    def job_log(self, repo: str, job_id: int) -> str:
        path = f"/repos/{repo}/actions/jobs/{job_id}/logs"
        request = urllib.request.Request(f"{self._api}{path}", headers=self._headers())
        try:
            with self._redirectless(request, self._timeout_s) as response:
                return _log_text(response)
        except urllib.error.HTTPError as exc:
            if exc.code not in REDIRECT_STATUSES:
                raise GitHubError(exc.code, path) from None
            location = str(exc.headers.get("Location") or "")
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise RunsError(f"GitHub could not be read for {path} ({type(exc).__name__})") from None
        target = urllib.parse.urlsplit(location)
        if target.scheme != "https" or not (target.hostname or "").endswith(LOG_HOST_SUFFIXES):
            raise RunsError(f"GitHub answered {path} with a log location outside {', '.join(LOG_HOST_SUFFIXES)}")
        try:
            size = self._log_size(location)
            tail = {"Range": f"bytes={size - MAX_LOG_BYTES}-{size - 1}"} if size > MAX_LOG_BYTES else {}
            with self._redirectless(urllib.request.Request(location, headers=tail), self._timeout_s) as response:
                return _log_text(response)
        except urllib.error.HTTPError as exc:
            raise RunsError(f"the log GitHub pointed {path} to answered {exc.code}") from None
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise RunsError(f"the log GitHub pointed {path} to could not be read ({type(exc).__name__})") from None

    def _log_size(self, location: str) -> int:
        try:
            with self._redirectless(urllib.request.Request(location, method="HEAD"), self._timeout_s) as response:
                return _content_length(response)
        except urllib.error.HTTPError:
            return 0

    def latest_artifact(self, repo: str, name: str) -> dict[str, Any] | None:
        artifacts = self._pages(f"/repos/{repo}/actions/artifacts", "artifacts", {"name": name})
        live = [artifact for artifact in artifacts if not artifact.get("expired")]
        live.sort(key=lambda artifact: str(artifact.get("created_at") or ""), reverse=True)
        return live[0] if live else None


def _content_length(response: Any) -> int:
    try:
        return int(response.headers.get("Content-Length") or 0)
    except ValueError:
        return 0


def _log_text(response: Any) -> str:
    return bytes(response.read(MAX_LOG_BYTES)).decode("utf-8", errors="replace")


def night_runs(
    github: GitHub,
    *,
    repo: str,
    step: Step,
    gate_jobs: Sequence[str],
    night: date,
    tz: ZoneInfo,
    offset_hours: int,
) -> list[RunInfo]:
    runs: list[RunInfo] = []
    for run in github.workflow_runs(repo, step.workflow, night_start(night, tz, offset_hours)):
        if night_of_run(run, tz, offset_hours) != night:
            continue
        if step.event is not None and run.get("event") != step.event:
            continue
        jobs: list[dict[str, Any]] = []
        if absent_without_job(step):
            jobs = github.run_jobs(repo, int(run["id"]))
            if not any(job.get("name") == step.job for job in jobs):
                continue
        elif run.get("status") == "completed":
            jobs = github.run_jobs(repo, int(run["id"]))
        view = view_jobs(jobs, gate_jobs)
        runs.append(
            RunInfo(
                id=int(run["id"]),
                url=str(run.get("html_url") or ""),
                created_at=parse_time(str(run["created_at"])),
                status=str(run.get("status") or ""),
                conclusion=str(run.get("conclusion") or ""),
                night=night,
                event=str(run.get("event") or ""),
                worked=did_work(run, jobs, step, gate_jobs),
                in_window=view.in_window,
                gate_only=view.gate_only,
                failed_job=view.failed_job,
                failed_step=view.failed_step,
                failed_job_id=view.failed_job_id,
            )
        )
    runs.sort(key=lambda info: info.created_at, reverse=True)
    return runs


def newest_worked(runs: Sequence[RunInfo]) -> RunInfo | None:
    return next((run for run in sorted(runs, key=lambda info: info.created_at, reverse=True) if run.worked), None)


def _write_output(values: dict[str, str]) -> None:
    path = os.environ.get("GITHUB_OUTPUT")
    if path:
        with Path(path).open("a", encoding="utf-8") as handle:
            handle.writelines(f"{key}={value}\n" for key, value in values.items())
    for key, value in values.items():
        print(f"{key}={value}")


def _github(args: argparse.Namespace) -> GitHub:
    token = os.environ.get(args.token_env, "").strip()
    if not token:
        raise RunsError(f"the environment variable {args.token_env} holds no token")
    return GitHub(args.api_url, token, args.timeout_s)


def _cmd_find(args: argparse.Namespace) -> int:
    chain = load_chain(args.chain)
    step = chain.step(args.step)
    try:
        tz = ZoneInfo(args.tz)
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise RunsError(f"unknown time zone {args.tz!r}") from exc
    try:
        night = date.fromisoformat(args.night)
    except ValueError as exc:
        raise RunsError(f"night {args.night!r} is not a YYYY-MM-DD date") from exc
    runs = night_runs(
        _github(args),
        repo=args.repo,
        step=step,
        gate_jobs=chain.gate_jobs,
        night=night,
        tz=tz,
        offset_hours=args.night_offset_hours,
    )
    found = newest_worked(runs)
    if found is None:
        _write_output({"found": "false", "run_id": "", "run_url": ""})
    else:
        _write_output({"found": "true", "run_id": str(found.id), "run_url": found.url})
    return EXIT_OK


def _cmd_artifact(args: argparse.Namespace) -> int:
    artifact = _github(args).latest_artifact(args.repo, args.name)
    run = (artifact or {}).get("workflow_run") or {}
    if artifact is None or not run.get("id"):
        _write_output({"found": "false", "run_id": ""})
    else:
        _write_output({"found": "true", "run_id": str(run["id"])})
    return EXIT_OK


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Find the runs of the nightly RC chain (rc_chain.yaml).")
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("find", "artifact"):
        command = sub.add_parser(name)
        command.add_argument("--repo", required=True, help="owner/name of the repository to read")
        command.add_argument("--api-url", required=True, help="the GitHub REST API URL ($GITHUB_API_URL)")
        command.add_argument("--token-env", required=True, help="the environment variable holding the token")
        command.add_argument("--timeout-s", required=True, type=float, help="seconds per GitHub request")
    find = sub.choices["find"]
    find.description = "Write found, run_id and run_url of the newest run of a step that did its work tonight."
    find.add_argument("--chain", required=True, type=Path, help="rc_chain.yaml")
    find.add_argument("--step", required=True, help="the step id in rc_chain.yaml")
    find.add_argument("--night", required=True, help="YYYY-MM-DD")
    find.add_argument("--tz", required=True, help="IANA time zone of the night, e.g. Europe/Prague")
    find.add_argument("--night-offset-hours", required=True, type=int, help="hours added before taking the date")
    artifact = sub.choices["artifact"]
    artifact.description = "Write found and run_id of the run that holds the newest unexpired artifact of a name."
    artifact.add_argument("--name", required=True, help="the artifact name")
    args = parser.parse_args(argv)
    try:
        return _cmd_find(args) if args.command == "find" else _cmd_artifact(args)
    except RunsError as exc:
        print(f"::error::runs: {exc}")
        return EXIT_ERROR


if __name__ == "__main__":
    sys.exit(main())
