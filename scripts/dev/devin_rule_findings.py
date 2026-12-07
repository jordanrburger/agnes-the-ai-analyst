from __future__ import annotations

import argparse
import json
import re
import subprocess
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path

REPO = "keboola/agnes-the-ai-analyst"
DEVIN_LOGINS = frozenset({"devin-ai-integration", "devin-ai-integration[bot]"})
PRINCIPLES = Path(__file__).resolve().parents[2] / "docs" / "ux-principles"
FINDING_PATH = re.compile(r"^(web/src/|app/web/static/css/)")
TEST_PATH = re.compile(r"\.(test|spec|stories)\.[jt]sx?$|/__tests__/")
COMPONENT_PATH = re.compile(r"^web/src/.*\.tsx$")
DECLARED_LISTS = re.compile(r"<(ActivityList|CollapsibleList|LandingList)\b")


@dataclass(frozen=True)
class Finding:
    pr: int
    path: str
    body: str


def principle_slugs(directory: Path = PRINCIPLES) -> list[str]:
    return sorted(p.stem for p in directory.glob("*.md") if p.stem.lower() != "readme")


def cited_rules(body: str, slugs: Iterable[str]) -> list[str]:
    return [slug for slug in slugs if re.search(rf"ux-principles/{re.escape(slug)}(?![\w-])|`{re.escape(slug)}`", body)]


def is_finding(comment: dict, since: date, until: date) -> bool:
    login = (comment.get("user") or {}).get("login", "")
    created = date.fromisoformat(comment["created_at"][:10])
    path = comment.get("path") or ""
    return (
        login in DEVIN_LOGINS
        and comment.get("in_reply_to_id") is None
        and since <= created <= until
        and bool(FINDING_PATH.search(path))
        and not TEST_PATH.search(path)
    )


def is_component_merge(files: Iterable[str]) -> bool:
    return any(COMPONENT_PATH.search(f) and not TEST_PATH.search(f) for f in files)


def per_hundred(count: int, merges: int) -> float:
    return round(100 * count / merges, 1) if merges else 0.0


def _gh_json(*args: str) -> list | dict:
    proc = subprocess.run(["gh", *args], capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        raise SystemExit(f"gh {' '.join(args[:2])} failed: {proc.stderr.strip()}")
    return json.loads(proc.stdout)


def _paged(endpoint: str) -> list[dict]:
    pages = _gh_json("api", "--paginate", "--slurp", endpoint)
    return [item for page in pages for item in page]


def fetch_findings(repo: str, since: date, until: date) -> list[Finding]:
    comments = _paged(f"repos/{repo}/pulls/comments?since={since.isoformat()}T00:00:00Z&per_page=100")
    return [
        Finding(pr=int(c["pull_request_url"].rsplit("/", 1)[1]), path=c["path"], body=c.get("body") or "")
        for c in comments
        if is_finding(c, since, until)
    ]


def _git(*args: str) -> str:
    return subprocess.run(["git", *args], capture_output=True, text=True, check=True).stdout


def fetch_component_merges(ref: str, since: date, until: date) -> list[str]:
    merges = _git(
        "log",
        "--first-parent",
        ref,
        f"--since={since.isoformat()}T00:00:00Z",
        f"--until={(until + timedelta(days=1)).isoformat()}T00:00:00Z",
        "--merges",
        "--format=%H",
    ).split()
    return [sha for sha in merges if is_component_merge(_git("diff", "--name-only", f"{sha}^1", sha).split())]


def uses_declared_lists(path: str, root: Path) -> bool:
    file = root / path
    return file.exists() and bool(DECLARED_LISTS.search(file.read_text(encoding="utf-8")))


def report(findings: list[Finding], merges: int, slugs: list[str], root: Path) -> dict:
    by_rule: Counter[str] = Counter()
    prs_by_rule: dict[str, set[int]] = {}
    on_declared_lists = 0
    for finding in findings:
        rules = cited_rules(finding.body, slugs)
        for rule in rules:
            by_rule[rule] += 1
            prs_by_rule.setdefault(rule, set()).add(finding.pr)
        if "list-quick-filter" in rules and uses_declared_lists(finding.path, root):
            on_declared_lists += 1
    return {
        "findings": len(findings),
        "component_merges": merges,
        "by_rule": {
            rule: {"findings": n, "prs": len(prs_by_rule[rule]), "per_100_merges": per_hundred(n, merges)}
            for rule, n in by_rule.most_common()
        },
        "list_quick_filter_on_declared_lists": on_declared_lists,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Count Devin review findings by the UX principle they cite, per merge that touched a component."
    )
    parser.add_argument("--since", type=date.fromisoformat, required=True)
    parser.add_argument("--until", type=date.fromisoformat, required=True)
    parser.add_argument("--repo", default=REPO)
    parser.add_argument("--ref", default="origin/main")
    args = parser.parse_args(argv)
    root = Path(__file__).resolve().parents[2]
    findings = fetch_findings(args.repo, args.since, args.until)
    merges = fetch_component_merges(args.ref, args.since, args.until)
    print(json.dumps(report(findings, len(merges), principle_slugs(), root), indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
