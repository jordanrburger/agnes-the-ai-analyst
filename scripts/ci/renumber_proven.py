from __future__ import annotations

import argparse
import json
import subprocess
import sys
from collections.abc import Callable, Iterable
from typing import Any
from urllib.parse import quote

COMPARE_FILE_CAP = 300
MIGRATIONS_TREE = "migrations/"
RENAMED = "renamed"
ANCESTOR_STATES = frozenset({"ahead", "identical"})
PULL_REQUEST_EVENT = "pull_request"
TEST_SHARD_JOBS = ("test-shard", "test-pg")

Api = Callable[[str], Any]


class NotProven(Exception):
    pass


def gh_api(path: str) -> Any:
    result = subprocess.run(["gh", "api", path], capture_output=True, text=True, check=True)
    return json.loads(result.stdout)


def bot_push_chain(pushes: Iterable[dict[str, Any]], head: str, bot_id: int) -> list[str]:
    ordered = list(pushes)
    if not ordered or ordered[0].get("after") != head:
        return []
    chain = [head]
    for push in ordered:
        if push.get("after") != chain[-1]:
            continue
        actor = push.get("actor") or {}
        if push.get("activity_type") != "push" or actor.get("id") != bot_id or actor.get("type") != "Bot":
            break
        chain.append(push["before"])
    return chain if len(chain) > 1 else []


def outside_branch(differs_from_main: Iterable[str], branch_side: Iterable[str]) -> list[str]:
    allowed = set(branch_side)
    return sorted(path for path in differs_from_main if not path.startswith(MIGRATIONS_TREE) and path not in allowed)


def _compare_files(api: Api, repo: str, base: str, head: str) -> list[dict[str, Any]]:
    files = api(f"repos/{repo}/compare/{base}...{head}").get("files") or []
    if len(files) >= COMPARE_FILE_CAP:
        raise NotProven(f"{base[:9]}...{head[:9]} lists {len(files)} files, the compare API may have cut it")
    return files


def _paths(files: Iterable[dict[str, Any]]) -> set[str]:
    return {path for entry in files for path in (entry["filename"], entry.get("previous_filename")) if path}


def _renamed_from(files: Iterable[dict[str, Any]]) -> dict[str, str]:
    return {entry["filename"]: entry["previous_filename"] for entry in files if entry.get("status") == RENAMED}


def check_step(api: Api, repo: str, main_branch: str, before: str, after: str) -> None:
    parents = [parent["sha"] for parent in api(f"repos/{repo}/commits/{after}").get("parents") or []]
    if len(parents) != 2 or parents[0] != before:
        raise NotProven(f"{after[:9]} is not a merge of {before[:9]} with main")
    main_parent = parents[1]
    status = api(f"repos/{repo}/compare/{main_parent}...{quote(main_branch, safe='')}").get("status")
    if status not in ANCESTOR_STATES:
        raise NotProven(f"{main_parent[:9]} is not on {main_branch} ({status})")
    branch_side = _paths(_compare_files(api, repo, main_parent, before))
    stray = outside_branch(_paths(_compare_files(api, repo, main_parent, after)), branch_side)
    if stray:
        moved_on_main = _renamed_from(_compare_files(api, repo, before, main_parent))
        stray = [path for path in stray if moved_on_main.get(path) not in branch_side]
    if stray:
        raise NotProven(f"{after[:9]} differs from main in {', '.join(stray[:5])}, which the branch did not change")


def proven_chain(api: Api, repo: str, branch: str, head: str, bot_id: int, main_branch: str) -> list[str]:
    ref = quote(f"refs/heads/{branch}", safe="")
    pushes = api(f"repos/{repo}/activity?ref={ref}&activity_type=push&per_page=100")
    chain = bot_push_chain(pushes, head, bot_id)
    if not chain:
        raise NotProven(f"the latest push of {head[:9]} onto {branch} is not the migration-renumber bot's")
    for after, before in zip(chain, chain[1:], strict=False):
        check_step(api, repo, main_branch, before, after)
    return chain


def _ran_test_shards(api: Api, repo: str, job_id: int) -> bool:
    job = api(f"repos/{repo}/actions/jobs/{job_id}")
    run_id, attempt = job["run_id"], job["run_attempt"]
    if api(f"repos/{repo}/actions/runs/{run_id}").get("event") != PULL_REQUEST_EVENT:
        return False
    jobs = api(f"repos/{repo}/actions/runs/{run_id}/attempts/{attempt}/jobs?per_page=100").get("jobs") or []
    return any(
        entry.get("conclusion") == "success" and str(entry.get("name", "")).startswith(TEST_SHARD_JOBS)
        for entry in jobs
    )


def job_passed(api: Api, repo: str, sha: str, check_name: str) -> bool:
    runs = api(f"repos/{repo}/commits/{sha}/check-runs?check_name={quote(check_name, safe='')}&per_page=100")
    return any(
        run.get("conclusion") == "success" and _ran_test_shards(api, repo, run["id"])
        for run in runs.get("check_runs") or []
    )


def main(argv: list[str] | None = None, api: Api = gh_api) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Exit 0 when the head of a pull request branch was pushed by the migration-renumber bot as a "
            "merge of main into the previous head, step by step back to a head someone else pushed."
        )
    )
    parser.add_argument("--repo", required=True)
    parser.add_argument("--branch", required=True)
    parser.add_argument("--head", required=True)
    parser.add_argument("--bot-id", type=int, required=True)
    parser.add_argument("--main-branch", default="main")
    parser.add_argument("--approved", help="exit 0 only when this commit is in the proven chain")
    parser.add_argument(
        "--passed-check",
        help="exit 0 only when this check passed on the head's first parent in a pull request run that ran test shards",
    )
    args = parser.parse_args(sys.argv[1:] if argv is None else argv)
    try:
        chain = proven_chain(api, args.repo, args.branch, args.head, args.bot_id, args.main_branch)
        if args.approved and args.approved not in chain[1:]:
            raise NotProven(f"{args.approved[:9]} is not a head this renumber chain started from")
        if args.passed_check and not job_passed(api, args.repo, chain[1], args.passed_check):
            raise NotProven(f"the {args.passed_check} check did not pass on {chain[1][:9]}")
    except NotProven as reason:
        print(f"renumber_proven: {reason}", file=sys.stderr)
        return 1
    except (subprocess.CalledProcessError, json.JSONDecodeError, KeyError, TypeError) as error:
        print(f"renumber_proven: could not read the push history: {error}", file=sys.stderr)
        return 1
    print(chain[1])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
