"""Delete remote branches nobody is working on any more.

`delete_branch_on_merge` only removes the head branch of a PR that merged
through the UI or the queue. Everything else stays forever: the branch of a
PR closed without merging, a branch pushed for CI and never opened as a PR,
a rebase backup. On this repository that was ~290 of ~350 branches.

A branch is deleted only when its newest PR is merged or closed, the branch
still points at that PR's head commit, and the PR closed more than
``CLOSED_GRACE_DAYS`` ago. GitHub keeps that commit under the PR's own ref
forever, so the "Restore branch" button on the PR page always brings it back.

Everything else is kept: the default branch, a branch with an open PR, a
branch that never had a PR, and a branch that received commits after its PR
closed. Deleting those last two would leave commits nothing points to, which
GitHub may eventually garbage-collect. A branch a ruleset protects from
deletion is reported and skipped.

Each deletion re-reads the branch first and deletes with
``git push --force-with-lease`` against the SHA it classified, so a branch
that gained a push or a PR during the run is kept. Any deletion failure other
than a ruleset refusal fails the run.

Dry-run by default; ``--apply`` deletes.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import urllib.request
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

CLOSED_GRACE_DAYS = 7

_API = "https://api.github.com"

# Two associated-PR lists per branch instead of one long one: any open PR at
# all (so an old open PR is never pushed off a truncated list by newer closed
# ones) and the newest PR, which is the one whose head decides.
_REF_FIELDS = """
  name
  target { oid ... on Commit { committedDate } }
  open: associatedPullRequests(first: 1, states: [OPEN]) {
    nodes { number state closedAt headRefOid }
  }
  latest: associatedPullRequests(
    first: 1, states: [OPEN, CLOSED, MERGED],
    orderBy: {field: CREATED_AT, direction: DESC}
  ) { nodes { number state closedAt headRefOid } }
"""

_LIST_QUERY = (
    """
query($owner: String!, $name: String!, $cursor: String) {
  repository(owner: $owner, name: $name) {
    defaultBranchRef { name }
    refs(refPrefix: "refs/heads/", first: 100, after: $cursor) {
      pageInfo { hasNextPage endCursor }
      nodes {"""
    + _REF_FIELDS
    + """}
    }
  }
}
"""
)

_ONE_QUERY = (
    """
query($owner: String!, $name: String!, $ref: String!) {
  repository(owner: $owner, name: $name) {
    ref(qualifiedName: $ref) {"""
    + _REF_FIELDS
    + """}
  }
}
"""
)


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

    if latest is None:
        return Decision(False, "no PR (commits would be unrecoverable)")
    return Decision(False, f"commits after PR #{latest.number} closed (would be unrecoverable)")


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


def _graphql(token: str, query: str, variables: dict) -> dict:
    payload = _request("POST", f"{_API}/graphql", token, {"query": query, "variables": variables})
    if payload.get("errors"):
        raise RuntimeError(f"GraphQL error: {payload['errors']}")
    return payload["data"]["repository"]


def _parse_branch(node: dict) -> Branch | None:
    target = node["target"] or {}
    committed = _parse_ts(target.get("committedDate"))
    if committed is None:  # a ref pointing at a tag/tree; leave it alone
        return None
    prs = {
        pr["number"]: PullRequest(
            number=pr["number"],
            state=pr["state"],
            closed_at=_parse_ts(pr["closedAt"]),
            head_oid=pr["headRefOid"],
        )
        for pr in node["open"]["nodes"] + node["latest"]["nodes"]
    }
    return Branch(node["name"], target["oid"], committed, list(prs.values()))


def fetch_branches(repo: str, token: str) -> tuple[str, list[Branch]]:
    owner, name = repo.split("/", 1)
    cursor: str | None = None
    branches: list[Branch] = []
    while True:
        repository = _graphql(token, _LIST_QUERY, {"owner": owner, "name": name, "cursor": cursor})
        refs = repository["refs"]
        branches.extend(b for b in map(_parse_branch, refs["nodes"]) if b is not None)
        if not refs["pageInfo"]["hasNextPage"]:
            return repository["defaultBranchRef"]["name"], branches
        cursor = refs["pageInfo"]["endCursor"]


def fetch_branch(repo: str, token: str, name: str) -> Branch | None:
    owner, repo_name = repo.split("/", 1)
    variables = {"owner": owner, "name": repo_name, "ref": f"refs/heads/{name}"}
    node = _graphql(token, _ONE_QUERY, variables)["ref"]
    return _parse_branch(node) if node else None


def delete_branch(name: str, expected_oid: str) -> str:
    """Delete ``name`` only if it still points at ``expected_oid``.

    ``git push --force-with-lease`` makes the check and the delete one atomic
    step on the server, so a push landing after the re-check cannot be lost.
    Returns ``deleted``, ``protected`` (a ruleset refused), ``changed`` (the
    branch moved) or ``error: …``.
    """
    ref = f"refs/heads/{name}"
    proc = subprocess.run(
        ["git", "push", f"--force-with-lease={ref}:{expected_oid}", "origin", "--delete", ref],
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode == 0:
        return "deleted"
    if "GH013" in proc.stderr:
        return "protected"
    if "stale info" in proc.stderr or "remote ref does not exist" in proc.stderr:
        return "changed"
    return "error: " + (proc.stderr.strip().splitlines() or ["git push failed"])[-1]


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
    doomed: list[tuple[Branch, Decision]] = []
    kept: list[tuple[Branch, Decision]] = []
    for branch in sorted(branches, key=lambda b: b.name):
        decision = classify(branch, default_branch=default_branch, now=now)
        (doomed if decision.delete else kept).append((branch, decision))

    rows: list[str] = []
    errors = 0
    for branch, decision in doomed:
        result = "dry-run"
        if args.apply:
            # Re-read right before deleting: a push, a new PR or a reopened PR
            # since the scan makes the branch active again.
            fresh = fetch_branch(args.repo, token, branch.name)
            if fresh is None:
                result = "gone"
            elif fresh.head_oid != branch.head_oid:
                result = "changed since scan, kept"
            elif not (redo := classify(fresh, default_branch=default_branch, now=now)).delete:
                result = f"kept ({redo.reason})"
            else:
                result = delete_branch(branch.name, branch.head_oid)
                errors += result.startswith("error")
        rows.append(f"| `{branch.name}` | `{branch.head_oid}` | {decision.reason} | {result} |")

    if args.apply:
        deleted = sum(row.endswith("| deleted |") for row in rows)
        headline = (
            f"Deleted {deleted} of {len(branches)} branches "
            f"({len(doomed)} candidates; the rest kept on re-check or refused)"
        )
    else:
        headline = f"Would delete (dry-run) {len(doomed)} of {len(branches)} branches"
    lines = [
        f"## Branch sweep: {headline}",
        "",
        'Restore one with the "Restore branch" button on its PR page.',
        "",
        "| Branch | Head SHA | Reason | Result |",
        "|---|---|---|---|",
        *rows,
        "",
        f"<details><summary>Kept {len(kept)} branches</summary>",
        "",
        "| Branch | Reason |",
        "|---|---|",
        *(f"| `{b.name}` | {d.reason} |" for b, d in kept),
        "",
        "</details>",
    ]
    report = "\n".join(lines) + "\n"

    print(report)
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as fh:
            fh.write(report)
    if errors:
        # A ruleset-protected or moved branch is expected; anything else
        # (permissions, rate limit, outage) must turn the run red.
        print(f"{errors} branch deletion(s) failed unexpectedly.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
