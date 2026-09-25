"""Delete remote branches nobody is working on any more.

`delete_branch_on_merge` only removes the head branch of a PR that merged
through the UI or the queue. Everything else stays forever: the branch of a
PR closed without merging, a branch pushed for CI and never opened as a PR,
a rebase backup. On this repository that was ~290 of ~350 branches.

A branch is deleted when nobody can still be relying on it:

* its newest PR is merged or closed, the branch still points at that PR's
  head commit, and the PR closed more than ``CLOSED_GRACE_DAYS`` ago; or
* it never had a PR (or received commits after its PR closed) and its head
  commit is older than ``NO_PR_MAX_AGE_DAYS``.

A branch with an open PR, and the default branch, are never touched. A branch
a ruleset protects from deletion is reported and skipped. Every deletion is
listed with its head SHA, so it can be restored with
``git push origin <sha>:refs/heads/<name>``; a branch whose PR was closed can
also be restored from the PR page.

Dry-run by default; ``--apply`` deletes.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

CLOSED_GRACE_DAYS = 7
NO_PR_MAX_AGE_DAYS = 30

_API = "https://api.github.com"

_QUERY = """
query($owner: String!, $name: String!, $cursor: String) {
  repository(owner: $owner, name: $name) {
    defaultBranchRef { name }
    refs(refPrefix: "refs/heads/", first: 100, after: $cursor) {
      pageInfo { hasNextPage endCursor }
      nodes {
        name
        target { oid ... on Commit { committedDate } }
        associatedPullRequests(
          first: 10, states: [OPEN, CLOSED, MERGED],
          orderBy: {field: CREATED_AT, direction: DESC}
        ) { nodes { number state closedAt headRefOid } }
      }
    }
  }
}
"""


@dataclass(frozen=True)
class PullRequest:
    number: int
    state: str  # OPEN | CLOSED | MERGED
    closed_at: datetime | None
    head_oid: str


@dataclass(frozen=True)
class Branch:
    name: str
    head_oid: str
    committed_at: datetime
    prs: list[PullRequest] = field(default_factory=list)


@dataclass(frozen=True)
class Decision:
    delete: bool
    reason: str


def classify(branch: Branch, *, default_branch: str, now: datetime) -> Decision:
    """Decide whether ``branch`` is abandoned. Pure; see the module docstring."""
    if branch.name == default_branch:
        return Decision(False, "default branch")
    open_prs = [pr for pr in branch.prs if pr.state == "OPEN"]
    if open_prs:
        return Decision(False, f"open PR #{open_prs[0].number}")

    latest = max(branch.prs, key=lambda pr: pr.number, default=None)
    if latest is not None and latest.head_oid == branch.head_oid and latest.closed_at:
        age = now - latest.closed_at
        verb = "merged" if latest.state == "MERGED" else "closed"
        if age > timedelta(days=CLOSED_GRACE_DAYS):
            return Decision(True, f"PR #{latest.number} {verb} {age.days} days ago")
        return Decision(False, f"PR #{latest.number} {verb} {age.days} days ago (grace)")

    age = now - branch.committed_at
    what = "commits after its PR closed" if latest is not None else "no PR"
    if age > timedelta(days=NO_PR_MAX_AGE_DAYS):
        return Decision(True, f"{what}, last commit {age.days} days ago")
    return Decision(False, f"{what}, last commit {age.days} days ago (recent)")


def _parse_ts(value: str | None) -> datetime | None:
    if not value:
        return None
    return datetime.fromisoformat(value)


def _request(method: str, url: str, token: str, body: dict | None = None) -> dict:
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header("Authorization", f"Bearer {token}")
    req.add_header("Accept", "application/vnd.github+json")
    with urllib.request.urlopen(req, timeout=60) as resp:
        raw = resp.read()
    return json.loads(raw) if raw else {}


def fetch_branches(repo: str, token: str) -> tuple[str, list[Branch]]:
    owner, name = repo.split("/", 1)
    cursor: str | None = None
    default_branch = ""
    branches: list[Branch] = []
    while True:
        payload = _request(
            "POST",
            f"{_API}/graphql",
            token,
            {"query": _QUERY, "variables": {"owner": owner, "name": name, "cursor": cursor}},
        )
        if payload.get("errors"):
            raise RuntimeError(f"GraphQL error: {payload['errors']}")
        repository = payload["data"]["repository"]
        default_branch = repository["defaultBranchRef"]["name"]
        refs = repository["refs"]
        for node in refs["nodes"]:
            target = node["target"] or {}
            committed = _parse_ts(target.get("committedDate"))
            if committed is None:  # a ref pointing at a tag/tree; leave it alone
                continue
            prs = [
                PullRequest(
                    number=pr["number"],
                    state=pr["state"],
                    closed_at=_parse_ts(pr["closedAt"]),
                    head_oid=pr["headRefOid"],
                )
                for pr in node["associatedPullRequests"]["nodes"]
            ]
            branches.append(Branch(node["name"], target["oid"], committed, prs))
        if not refs["pageInfo"]["hasNextPage"]:
            return default_branch, branches
        cursor = refs["pageInfo"]["endCursor"]


def delete_branch(repo: str, token: str, name: str) -> str | None:
    """Delete ``name``; return None on success or the reason it was refused."""
    url = f"{_API}/repos/{repo}/git/refs/heads/{urllib.parse.quote(name, safe='/')}"
    try:
        _request("DELETE", url, token)
    except urllib.error.HTTPError as exc:
        return f"HTTP {exc.code}"
    return None


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--repo", default=os.environ.get("GITHUB_REPOSITORY"))
    parser.add_argument("--apply", action="store_true", help="delete (default: dry-run)")
    args = parser.parse_args(argv)
    token = os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN")
    if not args.repo or not token:
        parser.error("--repo (or GITHUB_REPOSITORY) and GH_TOKEN/GITHUB_TOKEN are required")

    now = datetime.now(UTC)
    default_branch, branches = fetch_branches(args.repo, token)
    doomed = []
    for branch in sorted(branches, key=lambda b: b.name):
        decision = classify(branch, default_branch=default_branch, now=now)
        if decision.delete:
            doomed.append((branch, decision))

    mode = "Deleted" if args.apply else "Would delete (dry-run)"
    lines = [
        f"## Branch sweep: {mode} {len(doomed)} of {len(branches)} branches",
        "",
        "Restore one with `git push origin <sha>:refs/heads/<branch>`.",
        "",
        "| Branch | Head SHA | Reason | Result |",
        "|---|---|---|---|",
    ]
    failures = 0
    for branch, decision in doomed:
        result = "dry-run"
        if args.apply:
            refused = delete_branch(args.repo, token, branch.name)
            result = "deleted" if refused is None else f"skipped ({refused})"
            failures += refused is not None
        lines.append(f"| `{branch.name}` | `{branch.head_oid}` | {decision.reason} | {result} |")
    report = "\n".join(lines) + "\n"

    print(report)
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as fh:
            fh.write(report)
    if failures:
        # A ruleset-protected branch refuses deletion; that is expected, not an error.
        print(f"{failures} branch(es) refused deletion (likely protected by a ruleset).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
