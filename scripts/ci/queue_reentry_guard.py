#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from dataclasses import dataclass

DESCRIPTION = "Take a PR back out of the merge queue when it re-enters on the commit the queue ejected it for."
RETRY_LABEL = "queue-retry"
MAX_FAILURES_LISTED = 5
TEST_ID = re.compile(r"^(tests|connectors)/\S+\.py::\S")

_TIMELINE = """
query($owner: String!, $repo: String!, $number: Int!) {
  repository(owner: $owner, name: $repo) {
    pullRequest(number: $number) {
      id
      headRefOid
      labels(first: 50) { nodes { name } }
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


def decide(removal: Removal | None, head_at_ejection: str | None, head_now: str, has_retry_label: bool) -> Decision:
    if removal is None or removal.reason != "failed_checks":
        return Decision("allow", "no failed-checks ejection to compare against")
    if head_at_ejection is None:
        return Decision("allow", "the ejected head is unknown")
    if head_at_ejection != head_now:
        return Decision("allow", "a new commit was pushed since the ejection")
    if has_retry_label:
        return Decision("allow-once", f"the {RETRY_LABEL} label vouches for this re-entry")
    return Decision("dequeue", "re-entered on the commit the queue ejected for failed checks")


def comment_body(removal: Removal, head: str, failures: list[str], run_url: str | None) -> str:
    lines = [
        (
            f"Taken back out of the merge queue: on {removal.at} the queue ejected this PR for failed checks, "
            f"and it was queued again on the same commit (`{head[:9]}`), so it would fail the same way and "
            "rebuild every group behind it."
        ),
        "",
    ]
    if failures:
        lines.append("What failed:")
        lines.extend(f"- {failure}" for failure in failures[:MAX_FAILURES_LISTED])
        lines.append("")
    if run_url:
        lines.extend([f"Merge-group run: {run_url}", ""])
    lines.extend(
        [
            "Next step:",
            "- **Your change caused it:** push a fix; the next queue entry is allowed.",
            (
                f"- **A PR ahead of this one in the group, or a flake, caused it:** add the `{RETRY_LABEL}` label "
                "and queue it again. The label lets one re-entry through and is removed when it is used."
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


def _head_at_ejection(repo: str, group_commit: str) -> str | None:
    parents = json.loads(_gh("api", f"repos/{repo}/commits/{group_commit}", "--jq", "[.parents[].sha]"))
    return parents[1] if len(parents) > 1 else None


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


def main() -> int:
    parser = argparse.ArgumentParser(description=DESCRIPTION)
    parser.add_argument("--repo", required=True)
    parser.add_argument("--pr", type=int, required=True)
    args = parser.parse_args()

    owner, name = args.repo.split("/", 1)
    pr = _graphql(_TIMELINE, owner=owner, repo=name, number=args.pr)["data"]["repository"]["pullRequest"]
    nodes = pr["timelineItems"]["nodes"]
    removal = (
        Removal(nodes[0]["createdAt"], nodes[0]["reason"], (nodes[0].get("beforeCommit") or {}).get("oid"))
        if nodes
        else None
    )
    head_at_ejection = _head_at_ejection(args.repo, removal.group_commit) if removal and removal.group_commit else None
    labels = {label["name"] for label in pr["labels"]["nodes"]}
    decision = decide(removal, head_at_ejection, pr["headRefOid"], RETRY_LABEL in labels)
    print(f"#{args.pr}: {decision.action} ({decision.reason})")

    if decision.action == "allow-once":
        _gh("pr", "edit", str(args.pr), "--repo", args.repo, "--remove-label", RETRY_LABEL)
    elif decision.action == "dequeue":
        assert removal is not None and removal.group_commit is not None
        failures, run_url = _failures(args.repo, removal.group_commit)
        _graphql(_DEQUEUE, id=pr["id"])
        _gh(
            "pr",
            "comment",
            str(args.pr),
            "--repo",
            args.repo,
            "--body-file",
            "-",
            stdin=comment_body(removal, pr["headRefOid"], failures, run_url),
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
