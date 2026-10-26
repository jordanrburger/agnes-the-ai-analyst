from __future__ import annotations

import argparse
import json
import subprocess
import sys


def api(path: str) -> dict:
    result = subprocess.run(["gh", "api", path], capture_output=True, text=True, check=True)
    return json.loads(result.stdout)


def job_passed(repo: str, workflow: str, job: str, sha: str) -> bool:
    runs = api(f"repos/{repo}/actions/workflows/{workflow}/runs?head_sha={sha}&event=merge_group&per_page=100")
    for run in runs["workflow_runs"]:
        jobs = api(f"repos/{repo}/actions/runs/{run['id']}/jobs?per_page=100")
        if any(entry["name"] == job and entry["conclusion"] == "success" for entry in jobs["jobs"]):
            return True
    return False


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Exit 0 when a merge-queue run of the workflow passed the named job on the commit, 1 otherwise."
    )
    parser.add_argument("--repo", required=True)
    parser.add_argument("--workflow", required=True)
    parser.add_argument("--job", required=True)
    parser.add_argument("--sha", required=True)
    args = parser.parse_args(argv)
    try:
        passed = job_passed(args.repo, args.workflow, args.job, args.sha)
    except (subprocess.CalledProcessError, json.JSONDecodeError, KeyError) as exc:
        print(f"queue_job_passed: could not read the merge-queue runs: {exc}", file=sys.stderr)
        return 1
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
