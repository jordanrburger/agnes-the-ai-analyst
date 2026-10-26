#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import time
from dataclasses import dataclass

DESCRIPTION = "Take a PR back out of the merge queue until it re-ran what the queue left failed or unfinished."
RETRY_LABEL = "queue-retry"
MANUAL_REASON = "manual"
REMOVALS_READ = 20
RETEST_CHECK = "ejection-retest"
CI_WORKFLOW = "ci.yml"
CANCEL_WAIT_SECONDS = 120
CANCEL_POLL_SECONDS = 5
MAX_FAILURES_LISTED = 5
TEST_ID = re.compile(r"^(tests|connectors)/\S+\.py::\S")

_TIMELINE = """
query($owner: String!, $repo: String!, $number: Int!, $removals: Int!, $before: String) {
  repository(owner: $owner, name: $repo) {
    pullRequest(number: $number) {
      id
      headRefOid
      mergeQueueEntry { state }
      timelineItems(itemTypes: [REMOVED_FROM_MERGE_QUEUE_EVENT], last: $removals, before: $before) {
        pageInfo { hasPreviousPage startCursor }
        nodes { ... on RemovedFromMergeQueueEvent { createdAt reason beforeCommit { oid } } }
      }
    }
  }
}
"""

_DEQUEUE = """
mutation($id: ID!) { dequeuePullRequest(input: {id: $id}) { mergeQueueEntry { state } } }
"""


@dataclass(frozen=True)
class Removal:
    at: str
    reason: str
    group_commit: str | None


@dataclass(frozen=True)
class Decision:
    action: str
    reason: str


def latest_removal(nodes: list[dict]) -> Removal | None:
    for node in reversed(nodes):
        if (node.get("reason") or "").lower() != MANUAL_REASON:
            return Removal(node["createdAt"], node["reason"], (node.get("beforeCommit") or {}).get("oid"))
    return None


def decide(removal: Removal | None, retest: str, has_retry_label: bool) -> Decision:
    if removal is None or removal.reason != "failed_checks":
        return Decision("allow", "no failed-checks ejection")
    if has_retry_label:
        return Decision("allow-once", f"the {RETRY_LABEL} label vouches for this re-entry")
    if retest == "success":
        return Decision("allow", f"{RETEST_CHECK} passed on this head")
    return Decision("dequeue", f"{RETEST_CHECK} is {retest} on this head")


def comment_body(
    removal: Removal, head: str, retest: str, failures: list[str], run_url: str | None, rerun: str | None
) -> str:
    lines = [
        (
            f"Taken back out of the merge queue: on {removal.at} the queue ejected this PR for failed checks, "
            f"and `{RETEST_CHECK}` is **{retest}** on its head (`{head[:9]}`). The PR re-enters the queue once it "
            "has re-run, on its own CI, the test files the queue left failed or unfinished."
        ),
        "",
    ]
    if failures:
        lines.append("What failed:")
        lines.extend(f"- {failure}" for failure in failures[:MAX_FAILURES_LISTED])
        lines.append("")
    if run_url:
        lines.extend([f"Merge-group run: {run_url}", ""])
    absent = (
        f"CI is re-running on this head now ({rerun}); queue the PR again once `{RETEST_CHECK}` is green."
        if rerun
        else f"Re-run CI on this head (`gh run rerun` on its latest CI run, or push), then queue the PR again once "
        f"`{RETEST_CHECK}` is green."
    )
    steps = {
        "absent": absent,
        "pending": f"Wait for `{RETEST_CHECK}` to finish on this head, then queue the PR again.",
        "failure": "The re-run failed: fix it and push; the next CI run re-checks it.",
    }
    lines.extend(
        [
            "Next step:",
            f"- {steps.get(retest, steps['failure'])}",
            (
                f"- **A PR ahead of this one in the group caused it:** add the `{RETRY_LABEL}` label and queue it "
                "again. The label lets one re-entry through and is removed when it is used."
            ),
        ]
    )
    return "\n".join(lines)


def _gh(*args: str, stdin: str | None = None) -> str:
    return subprocess.run(["gh", *args], check=True, capture_output=True, text=True, input=stdin).stdout


def _graphql(query: str, **variables: object) -> dict:
    args = ["api", "graphql", "-f", f"query={query}"]
    for key, value in variables.items():
        args += ["-F" if isinstance(value, int) else "-f", f"{key}={value}"]
    return json.loads(_gh(*args))


def _since_ejection(run: dict, since: str) -> bool:
    started = run.get("started_at")
    return started >= since if started else run.get("status") != "completed"


def retest_status(check_runs: list[dict], since: str) -> str:
    runs = [run for run in check_runs if _since_ejection(run, since) and run.get("conclusion") != "skipped"]
    if not runs:
        return "absent"
    latest = max(runs, key=lambda run: run.get("started_at") or "~")
    if latest.get("status") != "completed":
        return "pending"
    return "success" if latest.get("conclusion") == "success" else "failure"


def _retest_status(repo: str, head: str, since: str) -> str:
    runs = json.loads(
        _gh(
            "api",
            f"repos/{repo}/commits/{head}/check-runs?check_name={RETEST_CHECK}&per_page=100",
            "--jq",
            ".check_runs",
        )
    )
    return retest_status(runs, since)


def rerun_plan(run: dict | None, since: str) -> str:
    if run is None:
        return "none"
    if run["status"] == "completed":
        return "rerun"
    return "running" if run["created_at"] >= since else "cancel"


def _ci_run_status(repo: str, run_id: int) -> str:
    return json.loads(_gh("api", f"repos/{repo}/actions/runs/{run_id}"))["status"]


def _rerun_ci(repo: str, head: str, since: str) -> str | None:
    runs = json.loads(
        _gh(
            "api",
            f"repos/{repo}/actions/workflows/{CI_WORKFLOW}/runs?head_sha={head}&event=pull_request&per_page=1",
            "--jq",
            "[.workflow_runs[] | {id, status, created_at, html_url}]",
        )
    )
    run = runs[0] if runs else None
    step = rerun_plan(run, since)
    if step == "none":
        return None
    assert run is not None
    if step == "running":
        return run["html_url"]
    if step == "cancel":
        _gh("api", "-X", "POST", f"repos/{repo}/actions/runs/{run['id']}/cancel")
        deadline = time.monotonic() + CANCEL_WAIT_SECONDS
        while _ci_run_status(repo, run["id"]) != "completed":
            if time.monotonic() > deadline:
                return None
            time.sleep(CANCEL_POLL_SECONDS)
    _gh("api", "-X", "POST", f"repos/{repo}/actions/runs/{run['id']}/rerun")
    return run["html_url"]


def _labels(repo: str, number: int) -> set[str]:
    return set(
        json.loads(_gh("pr", "view", str(number), "--repo", repo, "--json", "labels", "--jq", "[.labels[].name]"))
    )


def failing_tests(messages: list[str]) -> list[str]:
    tests = []
    for message in messages:
        first = message.strip().splitlines()[0] if message.strip() else ""
        if TEST_ID.match(first):
            tests.append(first[:200])
    return tests


def _failures(repo: str, group_commit: str) -> tuple[list[str], str | None]:
    runs = json.loads(
        _gh(
            "api",
            f"repos/{repo}/commits/{group_commit}/check-runs?per_page=100",
            "--jq",
            '[.check_runs[] | select(.conclusion == "failure") | {id, name, html_url}]',
        )
    )
    for run in runs:
        messages = json.loads(_gh("api", f"repos/{repo}/check-runs/{run['id']}/annotations", "--jq", "[.[].message]"))
        tests = failing_tests(messages)
        if tests:
            return tests, run["html_url"]
    named = [run for run in runs if run["name"] != "test"] or runs
    return [], named[0]["html_url"] if named else None


def _pull_request(owner: str, name: str, number: int) -> dict:
    def page(**before: str) -> dict:
        return _graphql(_TIMELINE, owner=owner, repo=name, number=number, removals=REMOVALS_READ, **before)["data"][
            "repository"
        ]["pullRequest"]

    pr = page()
    timeline = pr["timelineItems"]
    while latest_removal(timeline["nodes"]) is None and timeline["pageInfo"]["hasPreviousPage"]:
        earlier = page(before=timeline["pageInfo"]["startCursor"])["timelineItems"]
        timeline = {"nodes": [*earlier["nodes"], *timeline["nodes"]], "pageInfo": earlier["pageInfo"]}
    pr["timelineItems"] = timeline
    return pr


def main() -> int:
    parser = argparse.ArgumentParser(description=DESCRIPTION)
    parser.add_argument("--repo", required=True)
    parser.add_argument("--pr", type=int, required=True)
    parser.add_argument("--head", required=True, help="The PR head the enqueued event was raised for.")
    args = parser.parse_args()

    owner, name = args.repo.split("/", 1)
    pr = _pull_request(owner, name, args.pr)
    if pr["headRefOid"] != args.head:
        print(f"#{args.pr}: skip (the head moved since this enqueue)")
        return 0
    removal = latest_removal(pr["timelineItems"]["nodes"])
    retest = (
        _retest_status(args.repo, args.head, removal.at) if removal and removal.reason == "failed_checks" else "absent"
    )
    decision = decide(removal, retest, RETRY_LABEL in _labels(args.repo, args.pr))
    print(f"#{args.pr}: {decision.action} ({decision.reason})")
    if decision.action not in ("allow-once", "dequeue"):
        return 0

    current = _pull_request(owner, name, args.pr)
    if current["headRefOid"] != args.head or current["mergeQueueEntry"] is None:
        print(f"#{args.pr}: skip (the head or the queue entry changed while deciding)")
        return 0

    if decision.action == "allow-once":
        _gh("pr", "edit", str(args.pr), "--repo", args.repo, "--remove-label", RETRY_LABEL)
        return 0

    assert removal is not None
    _graphql(_DEQUEUE, id=current["id"])
    rerun = None
    if retest == "absent":
        try:
            rerun = _rerun_ci(args.repo, args.head, removal.at)
        except subprocess.CalledProcessError as error:
            print(f"#{args.pr}: could not re-run CI ({error.stderr.strip()[:200]})")
    try:
        failures, run_url = _failures(args.repo, removal.group_commit) if removal.group_commit else ([], None)
    except subprocess.CalledProcessError as error:
        print(f"#{args.pr}: could not read the failing tests ({error.stderr.strip()[:200]})")
        failures, run_url = [], None
    _gh(
        "pr",
        "comment",
        str(args.pr),
        "--repo",
        args.repo,
        "--body-file",
        "-",
        stdin=comment_body(removal, args.head, retest, failures, run_url, rerun),
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
