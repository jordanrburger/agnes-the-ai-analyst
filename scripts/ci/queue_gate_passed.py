#!/usr/bin/env python3
from __future__ import annotations

import argparse
import subprocess
import sys

GATE_JOB = "test"


def gate_passed(jobs: list[tuple[str, str]]) -> bool:
    return any(name == GATE_JOB and conclusion == "success" for name, conclusion in jobs)


def _gh_lines(endpoint: str, jq: str) -> list[str]:
    result = subprocess.run(
        ["gh", "api", "--paginate", endpoint, "--jq", jq], capture_output=True, text=True, check=False
    )
    if result.returncode != 0:
        raise RuntimeError(f"gh api {endpoint} failed: {result.stderr.strip()}")
    return [line for line in result.stdout.splitlines() if line.strip()]


def queue_gate_passed(repo: str, sha: str) -> bool:
    runs = _gh_lines(
        f"repos/{repo}/actions/workflows/ci.yml/runs?head_sha={sha}&event=merge_group&per_page=100",
        ".workflow_runs[].id",
    )
    for run_id in runs:
        lines = _gh_lines(
            f"repos/{repo}/actions/runs/{run_id}/jobs?per_page=100", '.jobs[] | "\\(.name)\\t\\(.conclusion)"'
        )
        jobs = [(name, conclusion) for name, _, conclusion in (line.partition("\t") for line in lines)]
        if gate_passed(jobs):
            return True
    return False


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Did the merge queue's required test gate pass on this SHA?")
    parser.add_argument("--repo", required=True)
    parser.add_argument("--sha", required=True)
    args = parser.parse_args(sys.argv[1:] if argv is None else argv)
    try:
        passed = queue_gate_passed(args.repo, args.sha)
    except RuntimeError as error:
        print(f"::warning title=Queue run lookup::{error}", file=sys.stderr)
        passed = False
    print(f"passed={'true' if passed else 'false'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
