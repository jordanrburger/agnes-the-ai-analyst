#!/usr/bin/env python3

from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

EXIT_OK = 0
EXIT_ERROR = 2
PER_PAGE = 100
ON_BRANCH_STATUSES = ("ahead", "identical")


class RunsError(Exception):
    pass


class GitHubError(RunsError):
    def __init__(self, status: int, path: str) -> None:
        super().__init__(f"GitHub answered {status} for {path}")
        self.status = status
        self.path = path


Opener = Callable[[urllib.request.Request, float], Any]


def _open(request: urllib.request.Request, timeout_s: float) -> Any:
    return urllib.request.urlopen(request, timeout=timeout_s)


class GitHub:
    def __init__(self, api_url: str, token: str, timeout_s: float, opener: Opener = _open) -> None:
        if not api_url.startswith("https://"):
            raise RunsError("the GitHub API URL must be an https:// URL")
        self._api = api_url.rstrip("/")
        self._token = token
        self._timeout_s = timeout_s
        self._open = opener

    def _headers(self) -> dict[str, str]:
        return {
            "Accept": "application/vnd.github+json",
            "Authorization": f"Bearer {self._token}",
            "X-GitHub-Api-Version": "2022-11-28",
        }

    def get(self, path: str, params: dict[str, str | int] | None = None) -> dict[str, Any]:
        query = f"?{urllib.parse.urlencode(params)}" if params else ""
        request = urllib.request.Request(f"{self._api}{path}{query}", headers=self._headers())
        try:
            with self._open(request, self._timeout_s) as response:
                data = json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            raise GitHubError(exc.code, path) from None
        except (urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
            raise RunsError(f"GitHub could not be read for {path} ({type(exc).__name__})") from None
        if not isinstance(data, dict):
            raise RunsError(f"GitHub answered a non-object for {path}")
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

    def latest_successful_run(self, repo: str, workflow: str, *, branch: str, event: str) -> dict[str, Any] | None:
        data = self.get(
            f"/repos/{repo}/actions/workflows/{urllib.parse.quote(workflow)}/runs",
            {"status": "success", "branch": branch, "event": event, "per_page": 1},
        )
        found = data.get("workflow_runs") or []
        return found[0] if found else None

    def run_jobs(self, repo: str, run_id: int) -> list[dict[str, Any]]:
        return self._pages(f"/repos/{repo}/actions/runs/{run_id}/jobs", "jobs", {})

    def is_on_branch(self, repo: str, sha: str, branch: str) -> bool:
        path = f"/repos/{repo}/compare/{urllib.parse.quote(sha)}...{urllib.parse.quote(branch)}"
        return self.get(path).get("status") in ON_BRANCH_STATUSES

    def latest_artifact(self, repo: str, name: str) -> dict[str, Any] | None:
        artifacts = self._pages(f"/repos/{repo}/actions/artifacts", "artifacts", {"name": name})
        live = [artifact for artifact in artifacts if not artifact.get("expired")]
        live.sort(key=lambda artifact: str(artifact.get("created_at") or ""), reverse=True)
        return live[0] if live else None


def unusable_reason(
    run: dict[str, Any],
    jobs: Sequence[dict[str, Any]],
    *,
    repo: str,
    workflow: str,
    branch: str,
    event: str,
    job: str,
    max_age: timedelta,
    now: datetime,
) -> str | None:
    if run.get("path") != f".github/workflows/{workflow}":
        return f"run {run.get('id')} is a run of {run.get('path')!r}, not of {workflow!r}"
    if (run.get("head_repository") or {}).get("full_name") != repo:
        return f"run {run.get('id')} ran on code from outside {repo}"
    if run.get("head_branch") != branch:
        return f"run {run.get('id')} ran on {run.get('head_branch')!r}, not {branch!r}"
    if run.get("event") != event:
        return f"run {run.get('id')} was started by {run.get('event')!r}, not {event!r}"
    if run.get("status") != "completed" or run.get("conclusion") != "success":
        return f"run {run.get('id')} did not complete successfully"
    try:
        created = datetime.fromisoformat(str(run.get("created_at")))
    except ValueError:
        return f"run {run.get('id')} has no readable creation time"
    if created.tzinfo is None or now - created > max_age:
        return f"run {run.get('id')} started at {run.get('created_at')}, more than {max_age} ago"
    if not any(item.get("name") == job and item.get("conclusion") == "success" for item in jobs):
        return f"run {run.get('id')} has no successful job {job!r}"
    return None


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


def _cmd_latest(args: argparse.Namespace) -> int:
    github = _github(args)
    run = github.latest_successful_run(args.repo, args.workflow, branch=args.branch, event=args.event)
    if run is None or not run.get("id"):
        reason: str | None = f"no successful {args.event} run of {args.workflow} on {args.branch}"
    else:
        reason = unusable_reason(
            run,
            github.run_jobs(args.repo, int(run["id"])),
            repo=args.repo,
            workflow=args.workflow,
            branch=args.branch,
            event=args.event,
            job=args.job,
            max_age=timedelta(hours=args.max_age_hours),
            now=datetime.now(UTC),
        )
        if reason is None and not github.is_on_branch(args.repo, str(run.get("head_sha") or ""), args.branch):
            reason = f"run {run['id']} tested {run.get('head_sha')!r}, which is not on {args.branch}"
    if run is None or reason is not None:
        print(f"::warning::runs: {reason}")
        _write_output({"found": "false", "run_id": "", "run_url": ""})
    else:
        _write_output({"found": "true", "run_id": str(run["id"]), "run_url": str(run.get("html_url") or "")})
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
    parser = argparse.ArgumentParser(description="Find the runs and artifacts the RC workflows compare against.")
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("latest", "artifact"):
        command = sub.add_parser(name)
        command.add_argument("--repo", required=True, help="owner/name of the repository to read")
        command.add_argument("--api-url", required=True, help="the GitHub REST API URL ($GITHUB_API_URL)")
        command.add_argument("--token-env", required=True, help="the environment variable holding the token")
        command.add_argument("--timeout-s", required=True, type=float, help="seconds per GitHub request")
    latest = sub.choices["latest"]
    latest.description = (
        "Write found, run_id and run_url of the newest successful run of a workflow on a branch, started by an "
        "event, whose named job succeeded and that is not older than a maximum age."
    )
    latest.add_argument("--workflow", required=True, help="the workflow file name, e.g. rc-acceptance-baseline.yml")
    latest.add_argument("--branch", required=True, help="the only branch whose runs count")
    latest.add_argument("--event", required=True, help="the only event whose runs count, e.g. workflow_dispatch")
    latest.add_argument("--job", required=True, help="the job that must have succeeded in the run")
    latest.add_argument("--max-age-hours", required=True, type=float, help="the oldest run that still counts")
    artifact = sub.choices["artifact"]
    artifact.description = "Write found and run_id of the run that holds the newest unexpired artifact of a name."
    artifact.add_argument("--name", required=True, help="the artifact name")
    args = parser.parse_args(argv)
    try:
        return _cmd_latest(args) if args.command == "latest" else _cmd_artifact(args)
    except RunsError as exc:
        print(f"::error::runs: {exc}")
        return EXIT_ERROR


if __name__ == "__main__":
    sys.exit(main())
