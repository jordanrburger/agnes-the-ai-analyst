#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from dataclasses import dataclass

DESCRIPTION = "Take a PR back out of the merge queue until it re-ran what the queue left failed or unfinished."
RETRY_LABEL = "queue-retry"
RETEST_LABEL = "ejection-retest"
RETEST_CHECK = "ejection-retest"
MAX_FAILURES_LISTED = 5
TEST_ID = re.compile(r"^(tests|connectors)/\S+\.py::\S")

_TIMELINE = """
query($owner: String!, $repo: String!, $number: Int!) {
  repository(owner: $owner, name: $repo) {
    pullRequest(number: $number) {
      id
      headRefOid
      mergeQueueEntry { state }
      timelineItems(itemTypes: [REMOVED_FROM_MERGE_QUEUE_EVENT], last: 1) {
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


def decide(removal: Removal | None, retest: str, has_retry_label: bool) -> Decision:
    if removal is None or removal.reason != "failed_checks":
        return Decision("allow", "no failed-checks ejection")
    if has_retry_label:
        return Decision("allow-once", f"the {RETRY_LABEL} label vouches for this re-entry")
    if retest == "success":
        return Decision("allow", f"{RETEST_CHECK} passed on this head")
    return Decision("dequeue", f"{RETEST_CHECK} is {retest} on this head")


def comment_body(removal: Removal, head: str, retest: str, failures: list[str], run_url: str | None) -> str:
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
    steps = {
        "absent": f"CI is re-running now (the `{RETEST_LABEL}` label started it); queue the PR again once `{RETEST_CHECK}` is green.",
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


def retest_status(check_runs: list[dict]) -> str:
    if not check_runs:
        return "absent"
    latest = max(check_runs, key=lambda run: run.get("started_at") or "")
    if latest.get("status") != "completed":
        return "pending"
    return "success" if latest.get("conclusion") == "success" else "failure"


def _retest_status(repo: str, head: str) -> str:
    runs = json.loads(
        _gh(
            "api",
            f"repos/{repo}/commits/{head}/check-runs?check_name={RETEST_CHECK}&per_page=100",
            "--jq",
            ".check_runs",
        )
    )
    return retest_status(runs)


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
    return _graphql(_TIMELINE, owner=owner, repo=name, number=number)["data"]["repository"]["pullRequest"]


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
    nodes = pr["timelineItems"]["nodes"]
    removal = (
        Removal(nodes[0]["createdAt"], nodes[0]["reason"], (nodes[0].get("beforeCommit") or {}).get("oid"))
        if nodes
        else None
    )
    retest = _retest_status(args.repo, args.head) if removal and removal.reason == "failed_checks" else "absent"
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
    if retest == "absent":
        _gh("pr", "edit", str(args.pr), "--repo", args.repo, "--add-label", RETEST_LABEL)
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
        stdin=comment_body(removal, args.head, retest, failures, run_url),
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
