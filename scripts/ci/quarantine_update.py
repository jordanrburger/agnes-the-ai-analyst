#!/usr/bin/env python3
from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
import re
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT))

from scripts.ci import quarantine
from scripts.ci.flakiness_score import exists_in_checkout

DESCRIPTION = (
    "Open a pull request that quarantines the tests scripts/ci/flaky_evidence.py flagged, each with its own Linear "
    "ticket, and comment on the ticket when a quarantine entry expired."
)
QUARANTINE_FILE = "tests/quarantine.json"
PYTEST_ID = re.compile(r"^(tests|connectors)/\S+\.py::\S")
VITEST_ID = re.compile(r"^web/\S+\.(?:test|spec)\.[cm]?[jt]sx? > \S")
KIND_WORDS = {
    "rerun_pass": "passed on its pytest rerun in the merge queue",
    "failed_attempt_then_rerun_passed": "failed in a pull_request run attempt that passed when re-run",
}
BRANCH_PREFIX = "bot/quarantine/"
TICKET_TITLE = "Flaky test: {test}"
TICKET_REF = re.compile(r"(?:^|/issue/)([A-Z][A-Z0-9]*-\d+)(?:/|$)")
EXPIRED_MARKER = "quarantine-expired-{digest}"
DRY_RUN_TICKET = "<new Linear ticket>"
MAX_RUNS_LISTED = 10
LINEAR_TOKEN_URL = "https://api.linear.app/oauth/token"
LINEAR_GRAPHQL_URL = "https://api.linear.app/graphql"
LINEAR_SCOPE = "read,write"
LINEAR_ENV = ("LINEAR_CLIENT_ID", "LINEAR_CLIENT_SECRET", "LINEAR_TEAM_ID", "LINEAR_PROJECT_ID", "LINEAR_ASSIGNEE_ID")
CLOSED_STATE_TYPES = ["completed", "canceled"]
COMMENTS_READ = 100


@dataclass(frozen=True)
class Proven:
    test: str
    runs: list[dict]
    reason: str
    added: str
    expires: str


@dataclass(frozen=True)
class Ticket:
    identifier: str
    url: str


class LinearError(RuntimeError):
    pass


class Linear:
    def __init__(self, token: str, timeout_s: int) -> None:
        self._token = token
        self._timeout_s = timeout_s

    @classmethod
    def from_client_credentials(cls, client_id: str, client_secret: str, timeout_s: int) -> Linear:
        basic = base64.b64encode(f"{client_id}:{client_secret}".encode()).decode()
        request = urllib.request.Request(
            LINEAR_TOKEN_URL,
            data=urllib.parse.urlencode({"grant_type": "client_credentials", "scope": LINEAR_SCOPE}).encode(),
            headers={"Authorization": f"Basic {basic}", "Content-Type": "application/x-www-form-urlencoded"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=timeout_s) as response:
                token = json.loads(response.read())["access_token"]
        except urllib.error.HTTPError as error:
            raise LinearError(f"Linear refused the client credentials (HTTP {error.code})") from None
        return cls(token, timeout_s)

    def graphql(self, query: str, variables: dict) -> dict:
        request = urllib.request.Request(
            LINEAR_GRAPHQL_URL,
            data=json.dumps({"query": query, "variables": variables}).encode(),
            headers={"Authorization": f"Bearer {self._token}", "Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=self._timeout_s) as response:
                body = json.loads(response.read())
        except urllib.error.HTTPError as error:
            raise LinearError(f"Linear API answered HTTP {error.code}") from None
        if body.get("errors"):
            raise LinearError("Linear API error: " + "; ".join(e.get("message", "") for e in body["errors"]))
        return body["data"]

    def open_ticket(self, team_id: str, title: str) -> Ticket | None:
        data = self.graphql(
            "query($team: ID!, $title: String!, $closed: [String!]) { issues(first: 1, filter: {"
            "team: {id: {eq: $team}}, title: {eq: $title}, state: {type: {nin: $closed}}}) "
            "{ nodes { identifier url } } }",
            {"team": team_id, "title": title, "closed": CLOSED_STATE_TYPES},
        )
        nodes = data["issues"]["nodes"]
        return Ticket(nodes[0]["identifier"], nodes[0]["url"]) if nodes else None

    def create_ticket(self, team_id: str, project_id: str, assignee_id: str, title: str, description: str) -> Ticket:
        data = self.graphql(
            "mutation($input: IssueCreateInput!) { issueCreate(input: $input) { success issue { identifier url } } }",
            {
                "input": {
                    "teamId": team_id,
                    "projectId": project_id,
                    "assigneeId": assignee_id,
                    "title": title,
                    "description": description,
                }
            },
        )
        created = data["issueCreate"]
        if not created["success"]:
            raise LinearError(f"Linear did not create {title!r}")
        return Ticket(created["issue"]["identifier"], created["issue"]["url"])

    def ticket_comments(self, identifier: str) -> tuple[str, list[str]]:
        data = self.graphql(
            "query($id: String!, $first: Int!) { issue(id: $id) { id comments(first: $first) { nodes { body } } } }",
            {"id": identifier, "first": COMMENTS_READ},
        )
        issue = data["issue"]
        return issue["id"], [node["body"] for node in issue["comments"]["nodes"]]

    def comment(self, issue_id: str, body: str) -> None:
        data = self.graphql(
            "mutation($input: CommentCreateInput!) { commentCreate(input: $input) { success } }",
            {"input": {"issueId": issue_id, "body": body}},
        )
        if not data["commentCreate"]["success"]:
            raise LinearError(f"Linear did not add the comment to {issue_id}")


@dataclass(frozen=True)
class LinearTarget:
    client: Linear
    team_id: str
    project_id: str
    assignee_id: str


def linear_from_env(env: dict[str, str], timeout_s: int, required: bool) -> LinearTarget | None:
    missing = [name for name in LINEAR_ENV if not env.get(name)]
    if missing:
        if required:
            raise SystemExit(f"::error::missing {', '.join(missing)}; a live run needs the Linear app and its target")
        return None
    client = Linear.from_client_credentials(env["LINEAR_CLIENT_ID"], env["LINEAR_CLIENT_SECRET"], timeout_s)
    return LinearTarget(client, env["LINEAR_TEAM_ID"], env["LINEAR_PROJECT_ID"], env["LINEAR_ASSIGNEE_ID"])


def test_exists(root: Path) -> Callable[[str], bool]:
    pytest_exists = exists_in_checkout(root)

    def check(test: str) -> bool:
        if VITEST_ID.match(test):
            path = root / quarantine.source_file(test)
            if not path.is_file():
                return False
            source = path.read_text(encoding="utf-8")
            return all(name in source for name in test.split(quarantine.VITEST_SEPARATOR)[1:])
        return bool(PYTEST_ID.match(test)) and pytest_exists(test)

    return check


def proven_flaky(
    flagged: list[dict], listed: Iterable[quarantine.Entry], exists: Callable[[str], bool], today: date
) -> list[Proven]:
    entries = list(listed)
    found = []
    for item in flagged:
        test = item["test"]
        if any(entry.matches(test) for entry in entries) or not exists(test):
            continue
        reason = (
            f"Failed and then passed on the same commit in {len(item['runs'])} CI runs within "
            f"{quarantine.DEFAULT_DAYS} days."
        )
        expires = today + timedelta(days=quarantine.DEFAULT_DAYS)
        found.append(Proven(test, item["runs"], reason, today.isoformat(), expires.isoformat()))
    return found


def add_entries(data: dict, entries: list[dict]) -> dict:
    known = {entry["test"] for entry in data["entries"]}
    return {**data, "entries": [*data["entries"], *(entry for entry in entries if entry["test"] not in known)]}


def expired(entries: Iterable[quarantine.Entry], today: date) -> list[quarantine.Entry]:
    return [entry for entry in entries if entry.expired(today)]


def ticket_identifier(issue: str) -> str | None:
    match = TICKET_REF.search(issue.strip())
    return match.group(1) if match else None


def expired_marker(entry: quarantine.Entry) -> str:
    digest = hashlib.sha256(f"{entry.test}|{entry.expires.isoformat()}".encode()).hexdigest()[:12]
    return EXPIRED_MARKER.format(digest=digest)


def run_link(repo: str, run_id: str) -> str:
    return f"https://github.com/{repo}/actions/runs/{run_id}"


def ticket_description(repo: str, item: Proven, owner: str) -> str:
    runs = "\n".join(
        f"- {run_link(repo, run['run'])} ({KIND_WORDS.get(run['kind'], run['kind'])}, {run['at']})"
        for run in item.runs[:MAX_RUNS_LISTED]
    )
    return "\n".join(
        [
            f"`{item.test}` failed and then passed on the same commit in {len(item.runs)} CI runs "
            f"within {quarantine.DEFAULT_DAYS} days:",
            "",
            runs,
            "",
            f"The quarantine pull request that links this ticket stops it gating until {item.expires}: a pytest test "
            "still runs and its failure is reported, a vitest test is skipped. A pytest quarantine hides only failures "
            "in the test itself, not in its fixtures. Fix it with the "
            f"`agnes-flaky-tests` skill; the fix removes the entry from `{QUARANTINE_FILE}` and closes this ticket.",
            "",
            f"Owner on GitHub: {owner}",
        ]
    )


def expired_comment(entry: quarantine.Entry) -> str:
    return "\n".join(
        [
            f"The quarantine of `{entry.test}` expired on {entry.expires}: the test gates pull requests and the "
            "merge queue again.",
            "",
            f"Fix it and remove the entry, delete the test, or renew the entry in `{QUARANTINE_FILE}` with a new "
            f"reason and expiry. Owner on GitHub: {entry.owner}.",
            "",
            expired_marker(entry),
        ]
    )


def pr_body(items: list[Proven], tickets: dict[str, Ticket]) -> str:
    lines = ["## Ticket", ""]
    lines += [tickets[item.test].url for item in items]
    lines += [
        "",
        "## Change",
        "",
        f"Quarantines {len(items)} test(s) that failed and then passed on the same commit in at least two CI runs "
        f"within {quarantine.DEFAULT_DAYS} days:",
        "",
    ]
    lines += [f"- `{item.test}` ({len(item.runs)} runs), {tickets[item.test].identifier}" for item in items]
    lines += [
        "",
        "Opened by `.github/workflows/quarantine-update.yml`. Merging it stops these tests from ejecting merge-queue "
        "entries until their entries expire; each linked ticket tracks the fix.",
    ]
    return "\n".join(lines)


def _gh(*args: str, stdin: str | None = None) -> str:
    return subprocess.run(["gh", *args], check=True, capture_output=True, text=True, input=stdin).stdout


def _git(*args: str) -> str:
    return subprocess.run(["git", *args], cwd=REPO_ROOT, check=True, capture_output=True, text=True).stdout


def open_bot_pr(repo: str) -> str | None:
    numbers = _gh(
        "api",
        "--paginate",
        f"repos/{repo}/pulls?state=open&per_page=100",
        "--jq",
        f".[] | select(.head.ref | startswith({json.dumps(BRANCH_PREFIX)})) | .number",
    ).split()
    return f"#{numbers[0]}" if numbers else None


def find_or_open_ticket(repo: str, item: Proven, owner: str, linear: LinearTarget | None, dry_run: bool) -> Ticket:
    title = TICKET_TITLE.format(test=item.test)
    found = linear.client.open_ticket(linear.team_id, title) if linear else None
    if found:
        return found
    if dry_run or linear is None:
        print(f"[dry-run] would open the Linear ticket {title!r}")
        return Ticket(DRY_RUN_TICKET, DRY_RUN_TICKET)
    return linear.client.create_ticket(
        linear.team_id, linear.project_id, linear.assignee_id, title, ticket_description(repo, item, owner)
    )


def quarantine_pr(
    repo: str, path: Path, items: list[Proven], owner: str, today: date, linear: LinearTarget | None, dry_run: bool
) -> None:
    blocking = open_bot_pr(repo)
    if blocking:
        print(f"a quarantine pull request is already open ({blocking}); the next run adds the rest")
        return
    tickets = {item.test: find_or_open_ticket(repo, item, owner, linear, dry_run) for item in items}
    data = json.loads(path.read_text(encoding="utf-8"))
    entries = [
        {
            "test": item.test,
            "reason": item.reason,
            "added": item.added,
            "expires": item.expires,
            "issue": tickets[item.test].identifier,
        }
        for item in items
    ]
    path.write_text(json.dumps(add_entries(data, entries), indent=2) + "\n", encoding="utf-8")
    if dry_run:
        print(f"[dry-run] would open a pull request with:\n{path.read_text(encoding='utf-8')}")
        return
    branch = f"{BRANCH_PREFIX}{today.isoformat()}"
    title = f"ci(quarantine): quarantine {len(items)} proven flaky test(s)"
    _git("checkout", "-B", branch)
    _git("add", str(path.relative_to(REPO_ROOT)))
    _git("commit", "-m", title)
    _git("push", "--force", "origin", f"HEAD:refs/heads/{branch}")
    url = _gh(
        "pr",
        "create",
        "--repo",
        repo,
        "--base",
        "main",
        "--head",
        branch,
        "--title",
        title,
        "--reviewer",
        owner,
        "--assignee",
        owner,
        "--body-file",
        "-",
        stdin=pr_body(items, tickets),
    ).strip()
    print(f"opened {url}")


def escalate_expired(entries: list[quarantine.Entry], linear: LinearTarget | None, dry_run: bool) -> None:
    for entry in entries:
        identifier = ticket_identifier(entry.issue)
        if identifier is None:
            print(f"::warning::{entry.test}: expired on {entry.expires}, and {entry.issue!r} is not a Linear ticket")
            continue
        print(f"::warning::{entry.test}: quarantine expired on {entry.expires} ({identifier}, owner {entry.owner})")
        if linear is None:
            print(f"[dry-run] would comment on {identifier}")
            continue
        issue_id, comments = linear.client.ticket_comments(identifier)
        if any(expired_marker(entry) in body for body in comments):
            continue
        if dry_run:
            print(f"[dry-run] would comment on {identifier}")
            continue
        linear.client.comment(issue_id, expired_comment(entry))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=DESCRIPTION)
    parser.add_argument("--repo", required=True)
    parser.add_argument("--flagged", type=Path, required=True, help="the --out file of scripts/ci/flaky_evidence.py")
    parser.add_argument("--quarantine", type=Path, default=REPO_ROOT / QUARANTINE_FILE)
    parser.add_argument("--timeout-s", type=int, required=True, help="timeout of one Linear API call")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)
    linear = linear_from_env(dict(os.environ), args.timeout_s, required=not args.dry_run)
    today = datetime.now(UTC).date()
    entries = quarantine.load(args.quarantine)
    owner = json.loads(args.quarantine.read_text(encoding="utf-8"))["default_owner"]
    escalate_expired(expired(entries, today), linear, args.dry_run)
    flagged = json.loads(args.flagged.read_text(encoding="utf-8"))
    items = proven_flaky(flagged, entries, test_exists(REPO_ROOT), today)
    print(f"{len(items)} proven flaky test(s) to quarantine")
    if items:
        quarantine_pr(args.repo, args.quarantine, items, owner, today, linear, args.dry_run)
    return 0


if __name__ == "__main__":
    sys.exit(main())
