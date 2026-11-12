#!/usr/bin/env python3
from __future__ import annotations

import argparse
import ast
import json
import subprocess
import sys
from dataclasses import dataclass

DESCRIPTION = "Take a PR back out of the merge queue when it raises the CLAUDE.md size cap without a person's approval."
CAP_FILE = "tests/test_claude_md_router.py"
CAP_NAMES = ("MAX_LINES", "MAX_BYTES")
HUMAN_ACCOUNT_TYPE = "User"
DECIDING_STATES = frozenset({"APPROVED", "CHANGES_REQUESTED", "DISMISSED"})

_CURRENT = """
query($owner: String!, $repo: String!, $number: Int!) {
  repository(owner: $owner, name: $repo) {
    pullRequest(number: $number) { id headRefOid mergeQueueEntry { state } }
  }
}
"""

_DEQUEUE = """
mutation($id: ID!) { dequeuePullRequest(input: {id: $id}) { mergeQueueEntry { state } } }
"""


@dataclass(frozen=True)
class Decision:
    action: str
    reason: str


def _cap_assignment(node: ast.stmt) -> tuple[str, int] | None:
    if (
        isinstance(node, ast.Assign)
        and len(node.targets) == 1
        and isinstance(node.targets[0], ast.Name)
        and node.targets[0].id in CAP_NAMES
        and isinstance(node.value, ast.Constant)
        and type(node.value.value) is int
    ):
        return node.targets[0].id, node.value.value
    return None


def _rebinds(tree: ast.Module) -> dict[str, int]:
    counts = dict.fromkeys(CAP_NAMES, 0)
    for node in ast.walk(tree):
        if isinstance(node, ast.Name) and node.id in CAP_NAMES and isinstance(node.ctx, (ast.Store, ast.Del)):
            counts[node.id] += 1
        elif isinstance(node, (ast.Global, ast.Nonlocal)):
            for name in node.names:
                if name in CAP_NAMES:
                    counts[name] += 1
    return counts


def cap_values(source: str | None) -> dict[str, int] | None:
    if source is None:
        return None
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return {}
    rebinds = _rebinds(tree)
    values: dict[str, int] = {}
    for node in tree.body:
        assignment = _cap_assignment(node)
        if assignment and rebinds[assignment[0]] == 1:
            values[assignment[0]] = assignment[1]
    return values


def _without_cap_values(source: str) -> str | None:
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return None
    for node in tree.body:
        if _cap_assignment(node) and isinstance(node, ast.Assign):
            node.value = ast.Constant(value=0)
    return ast.dump(tree)


def other_changes(base_source: str | None, head_source: str | None) -> bool:
    if base_source is None or head_source is None:
        return False
    base, head = _without_cap_values(base_source), _without_cap_values(head_source)
    return base is None or head is None or base != head


def cap_raises(base_source: str | None, head_source: str | None) -> list[str]:
    base, head = cap_values(base_source), cap_values(head_source)
    if base is None:
        return []
    if head is None:
        return [f"{CAP_FILE} is deleted"]
    raises = []
    for name in CAP_NAMES:
        if name not in base:
            continue
        if name not in head:
            raises.append(f"{name} is no longer one plain integer assignment")
        elif head[name] > base[name]:
            raises.append(f"{name} {base[name]} -> {head[name]}")
    if other_changes(base_source, head_source):
        raises.append(f"{CAP_FILE} changes beyond the two cap values")
    return raises


def human_approver(reviews: list[dict], head: str) -> str | None:
    latest: dict[str, dict] = {}
    for review in reviews:
        user = review.get("user") or {}
        if user.get("type") != HUMAN_ACCOUNT_TYPE or review.get("state") not in DECIDING_STATES:
            continue
        latest[user["login"]] = review
    for login, review in latest.items():
        if review["state"] == "APPROVED" and review.get("commit_id") == head:
            return login
    return None


def decide(raises: list[str], approver: str | None) -> Decision:
    if not raises:
        return Decision("allow", "the CLAUDE.md size cap is unchanged or lowered")
    if approver:
        return Decision("allow", f"{approver} approved this head")
    return Decision("dequeue", "; ".join(raises))


def comment_body(raises: list[str], head: str) -> str:
    lines = [
        (
            f"Taken back out of the merge queue: this PR raises or changes the root `CLAUDE.md` size cap in "
            f"`{CAP_FILE}`, and nobody but a bot has approved its head (`{head[:9]}`)."
        ),
        "",
        "What changed:",
        *(f"- {item}" for item in raises),
        "",
        "Next step:",
        (
            "- Prefer keeping the cap: move the new text to the file the router links for that area "
            "(`.claude/rules/`, a skill reference, `CONTRIBUTING.md` or `docs/`) and leave a pointer in `CLAUDE.md`."
        ),
        (
            "- If the cap really has to grow, a person approves this head (an approval from Devin or another bot "
            "does not count), then queue the PR again."
        ),
    ]
    return "\n".join(lines)


def _gh(*args: str) -> str:
    return subprocess.run(["gh", *args], check=True, capture_output=True, text=True).stdout


def _file_at(repo: str, ref: str) -> str | None:
    try:
        return _gh(
            "api",
            "-H",
            "Accept: application/vnd.github.raw+json",
            f"repos/{repo}/contents/{CAP_FILE}?ref={ref}",
        )
    except subprocess.CalledProcessError as error:
        if "404" in (error.stderr or ""):
            return None
        raise


def _reviews(repo: str, pr: int) -> list[dict]:
    pages = json.loads(_gh("api", "--paginate", "--slurp", f"repos/{repo}/pulls/{pr}/reviews?per_page=100"))
    return [review for page in pages for review in page]


def _current(repo: str, pr: int) -> dict:
    owner, name = repo.split("/", 1)
    data = json.loads(
        _gh(
            "api",
            "graphql",
            "-f",
            f"query={_CURRENT}",
            "-f",
            f"owner={owner}",
            "-f",
            f"repo={name}",
            "-F",
            f"number={pr}",
        )
    )
    return data["data"]["repository"]["pullRequest"]


def still_queued_at(current: dict, head: str) -> bool:
    return current.get("headRefOid") == head and current.get("mergeQueueEntry") is not None


def _dequeue(repo: str, pr: int, head: str, body: str) -> bool:
    current = _current(repo, pr)
    if not still_queued_at(current, head):
        return False
    _gh("api", "graphql", "-f", f"query={_DEQUEUE}", "-f", f"id={current['id']}")
    _gh("pr", "comment", str(pr), "--repo", repo, "--body", body)
    return True


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=DESCRIPTION)
    parser.add_argument("--repo", required=True)
    parser.add_argument("--pr", required=True, type=int)
    parser.add_argument("--head", required=True)
    parser.add_argument("--base-ref", required=True)
    args = parser.parse_args(argv)

    raises = cap_raises(_file_at(args.repo, args.base_ref), _file_at(args.repo, args.head))
    approver = human_approver(_reviews(args.repo, args.pr), args.head) if raises else None
    decision = decide(raises, approver)
    print(f"#{args.pr} {decision.action}: {decision.reason}")
    if decision.action == "dequeue" and not _dequeue(args.repo, args.pr, args.head, comment_body(raises, args.head)):
        print(f"#{args.pr} skipped: the head moved or the PR left the queue since this event")
    return 0


if __name__ == "__main__":
    sys.exit(main())
