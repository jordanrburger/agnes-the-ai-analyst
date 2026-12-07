from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from collections import Counter
from collections.abc import Iterable
from dataclasses import asdict, dataclass
from datetime import UTC, date, datetime, timedelta

REPO = "keboola/agnes-the-ai-analyst"
DEVIN = "devin-ai-integration[bot]"
STYLESHEET = re.compile(r"^(web/src/.*|app/web/static/css/.*)\.css$")

TOKEN = re.compile(
    r"--ds-(state|radius|disabled|focus)|\bD21\b|state[- ]token|radius token|disabled[- ]opacity|"
    r"focus[- ](outline|ring)|hover (colou?r|background|fill)|hard-?coded (colou?r|radius|hover)|"
    r"literal (colou?r|radius|value)|instead of (the|a) token",
    re.IGNORECASE,
)
REACH = re.compile(
    r"specificity|more specific|loses to|over-?rides?|over-?riding|cascade|restyles?|!important|"
    r"selector|never reaches|cannot (change|override|reach)|does not reach|also affects|reach(es)? non|"
    r"misses?|omits?|ungated|even when|excludes?|design[- ]system (button|component)|another pattern",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class Finding:
    pr: int
    path: str
    created_at: str
    url: str
    kind: str
    title: str


def gh_json_lines(args: list[str]) -> Iterable[dict]:
    out = subprocess.run(["gh", *args], check=True, capture_output=True, text=True).stdout
    return (json.loads(line) for line in out.splitlines() if line.strip())


def without_comments(raw: str) -> str:
    return re.sub(r"<!--.*?-->", "", raw, flags=re.DOTALL)


def classify(raw: str) -> str:
    body = without_comments(raw)
    headline = title_of(body)
    if TOKEN.search(headline):
        return "token"
    if REACH.search(body):
        return "reach"
    if TOKEN.search(body):
        return "token"
    return "other"


def title_of(body: str) -> str:
    first = next((line for line in body.splitlines() if line.strip()), "")
    return re.sub(r"[#*`<>]", "", first).strip()[:140]


def findings(repo: str, since: date, until: date) -> list[Finding]:
    rows = gh_json_lines(
        [
            "api",
            "--paginate",
            f"repos/{repo}/pulls/comments?since={since.isoformat()}T00:00:00Z&per_page=100&sort=created&direction=asc",
            "--jq",
            ".[] | {login: .user.login, reply: .in_reply_to_id, path, created_at, url: .html_url, "
            'pr: (.pull_request_url | split("/") | last | tonumber), body}',
        ]
    )
    return [
        Finding(
            pr=row["pr"],
            path=row["path"],
            created_at=row["created_at"],
            url=row["url"],
            kind=classify(row["body"]),
            title=title_of(without_comments(row["body"])),
        )
        for row in rows
        if row["login"] == DEVIN
        and row["reply"] is None
        and STYLESHEET.match(row["path"])
        and since.isoformat() <= row["created_at"][:10] < until.isoformat()
    ]


def css_merges(since: date, until: date, ref: str) -> int:
    out = subprocess.run(
        [
            "git",
            "log",
            ref,
            "--first-parent",
            "--merges",
            f"--since={since.isoformat()}T00:00:00Z",
            f"--until={until.isoformat()}T00:00:00Z",
            "--format=%H",
            "--",
            "web/src/*.css",
            "app/web/static/css/*.css",
        ],
        check=True,
        capture_output=True,
        text=True,
    ).stdout
    return len(out.split())


def report(found: list[Finding], merges: int, since: date, until: date) -> dict:
    kinds = Counter(f.kind for f in found)
    targeted = kinds["token"] + kinds["reach"]
    return {
        "since": since.isoformat(),
        "until": until.isoformat(),
        "stylesheet_findings": len(found),
        "by_kind": dict(kinds),
        "css_merges": merges,
        "token_and_reach_per_css_merge": round(targeted / merges, 3) if merges else None,
    }


def main(argv: list[str] | None = None) -> int:
    today = datetime.now(tz=UTC).date()
    parser = argparse.ArgumentParser(
        description=(
            "Count Devin review findings placed on stylesheets in the window, on any PR merged or not, "
            "per first-parent merge to main in the same window that touched a stylesheet."
        )
    )
    parser.add_argument("--since", type=date.fromisoformat, default=today - timedelta(days=30))
    parser.add_argument("--until", type=date.fromisoformat, default=today)
    parser.add_argument("--repo", default=REPO)
    parser.add_argument("--ref", default="origin/main")
    parser.add_argument("--list", action="store_true", help="print every finding with its kind")
    args = parser.parse_args(argv)

    found = findings(args.repo, args.since, args.until)
    summary = report(found, css_merges(args.since, args.until, args.ref), args.since, args.until)
    if args.list:
        summary["findings"] = [asdict(f) for f in found]
    json.dump(summary, sys.stdout, indent=2)
    sys.stdout.write("\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
