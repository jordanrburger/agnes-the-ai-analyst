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
from pathlib import Path
from typing import Any

EXIT_OK = 0
EXIT_ERROR = 2
PER_PAGE = 100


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

    def latest_successful_run(self, repo: str, workflow: str) -> dict[str, Any] | None:
        data = self.get(
            f"/repos/{repo}/actions/workflows/{urllib.parse.quote(workflow)}/runs",
            {"status": "success", "per_page": 1},
        )
        found = data.get("workflow_runs") or []
        return found[0] if found else None

    def latest_artifact(self, repo: str, name: str) -> dict[str, Any] | None:
        artifacts = self._pages(f"/repos/{repo}/actions/artifacts", "artifacts", {"name": name})
        live = [artifact for artifact in artifacts if not artifact.get("expired")]
        live.sort(key=lambda artifact: str(artifact.get("created_at") or ""), reverse=True)
        return live[0] if live else None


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
    run = _github(args).latest_successful_run(args.repo, args.workflow)
    if run is None or not run.get("id"):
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
    latest.description = "Write found, run_id and run_url of the newest successful run of a workflow."
    latest.add_argument("--workflow", required=True, help="the workflow file name, e.g. rc-baseline.yml")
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
