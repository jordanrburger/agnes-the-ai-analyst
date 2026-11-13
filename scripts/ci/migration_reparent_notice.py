"""Comment the renumber plan on open pull requests whose Alembic revision lost its parent.

Run after a migration lands on main. Every open, non-draft pull request into main is read
as data (its revision files are parsed with ast, never imported or executed); one whose
own revisions no longer sit on main's head gets a comment with the exact
renumber_migration.py plan, and one that reuses a revision id main now holds with other
content gets a comment that asks for a person. A pull request's own revisions are the files
GitHub lists as changed against its merge base with main; any other revision on its head came
from an older main and is left to the merge. A pull request gets one comment per push: while
its head is unchanged the comment is edited to follow main, and a new one is posted only after
the author pushed.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

from scripts.dev.renumber_migration import (
    REPAIRS_DIR,
    VERSIONS_DIR,
    RenumberError,
    Revision,
    base_revisions,
    own_chain,
    plan,
    single_head,
)

MARKER = "<!-- migration-reparent-notice:{head}:{sha} -->"
MARKER_RE = re.compile(r"<!-- migration-reparent-notice:(?P<head>[^:\s]+):(?P<sha>[0-9a-f]+) -->")
PR_REF = "refs/agnes-notice/pr/{n}"
BOT_LOGIN = "github-actions[bot]"
RESOLVED = "resolved"
FOOTER = "\n\n_Posted by the migration re-parent notice workflow._"


@dataclass(frozen=True)
class OpenPr:
    number: int
    head_sha: str
    head_repo: str = ""
    head_ref: str = ""
    labels: frozenset[str] = frozenset()


@dataclass(frozen=True)
class Posted:
    comment_id: int
    head: str
    sha: str


def collision_notice(base: dict[str, Revision], branch: dict[str, Revision], own_paths: frozenset[str]) -> str | None:
    clashes = sorted(
        rid
        for rid, rev in branch.items()
        if rev.path in own_paths
        and rid in base
        and (rev.fingerprint, rev.parents) != (base[rid].fingerprint, base[rid].parents)
    )
    if not clashes:
        return None
    names = ", ".join(f"`{rid}`" for rid in clashes)
    return (
        f"main now holds revision {names} with different content than this pull request's revision of the "
        "same id. `renumber_migration.py` cannot fix that: a database this branch's image already migrated may "
        "carry the id, which now names main's revision. A person has to decide how to repair it; see "
        "`docs/migrations.md` → *A database stranded by a renumbered revision*. Do not merge `main` and resolve "
        "the conflict by hand."
    )


def notice(
    base: dict[str, Revision],
    branch: dict[str, Revision],
    reserved: frozenset[str],
    n: int,
    own_paths: frozenset[str],
) -> str | None:
    head = single_head(base, "the base branch")
    if not own_paths:
        return None
    collided = collision_notice(base, branch, own_paths)
    if collided:
        return collided
    if not any(rid not in base for rid in branch):
        return None
    chain = own_chain(base, branch)
    if chain[0].parents == (head,):
        return None
    _, moves = plan(base, branch, reserved)
    lines = "\n".join(
        f"- `{move.old.revision}` on `{move.old.parents[0]}` → `{move.new_id}` on `{move.new_parent}`" for move in moves
    )
    return (
        f"Another migration landed on main, so this pull request's Alembic revision no longer sits on main's "
        f"head `{head}`. The merge queue will refuse it until it is re-parented.\n\n"
        "```bash\n"
        "git fetch origin && git merge origin/main\n"
        "git diff --name-only --diff-filter=U\n"
        "python3 scripts/dev/renumber_migration.py\n"
        "```\n\n"
        "If the conflict list names a file under `migrations/versions/`, stop: `git merge --abort` and ask a "
        "person, because both pull requests added the same revision id. Otherwise resolve conflicts outside "
        "`migrations/` by hand and run the script. Its plan against the current main:\n\n"
        f"{lines}\n\n"
        "Review the staged diff, commit it (with any `migrations/renumbered/*.json` the script wrote), push, and "
        f"arm auto-merge again: `gh pr merge {n} --merge --auto`."
    )


def decide(posted: Posted | None, head: str, sha: str) -> str:
    if head == RESOLVED:
        return "edit" if posted is not None and posted.head != RESOLVED else "skip"
    if posted is None or posted.sha != sha:
        return "post"
    if posted.head == head:
        return "skip"
    return "edit"


def _run(cmd: list[str]) -> str:
    result = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if result.returncode != 0:
        raise RenumberError(f"{' '.join(cmd[:3])} failed: {result.stderr.strip()}")
    return result.stdout


def _git(checkout: Path, *args: str) -> str:
    return _run(["git", "-C", str(checkout), *args])


def _gh(*args: str) -> str:
    return _run(["gh", *args])


def open_prs(repo: str, base_branch: str) -> list[OpenPr]:
    rows = _gh(
        "api",
        "--paginate",
        f"repos/{repo}/pulls?state=open&base={base_branch}&per_page=100",
        "--jq",
        '.[] | select(.draft | not) | [.number, .head.sha, .head.repo.full_name // "", .head.ref, '
        '([.labels[].name] | join(","))] | @tsv',
    )
    return [
        OpenPr(int(number), sha, head_repo, head_ref, frozenset(filter(None, labels.split(","))))
        for number, sha, head_repo, head_ref, labels in (line.split("\t") for line in rows.splitlines() if line)
    ]


def fetch_heads(checkout: Path, prs: list[OpenPr]) -> set[int]:
    def refspec(pr: OpenPr) -> str:
        return f"+{pr.head_sha}:{PR_REF.format(n=pr.number)}"

    fetch = ["fetch", "-q", "--no-tags", "--depth=1", "origin"]
    try:
        _git(checkout, *fetch, *(refspec(pr) for pr in prs))
        return {pr.number for pr in prs}
    except RenumberError:
        fetched: set[int] = set()
        for pr in prs:
            try:
                _git(checkout, *fetch, refspec(pr))
            except RenumberError as exc:
                print(f"#{pr.number}: skipped, {exc}", file=sys.stderr)
                continue
            fetched.add(pr.number)
        return fetched


def own_revision_paths(repo: str, n: int) -> frozenset[str]:
    rows = _gh(
        "api",
        "--paginate",
        f"repos/{repo}/pulls/{n}/files?per_page=100",
        "--jq",
        '.[] | select(.status != "removed") | .filename',
    )
    return frozenset(path for path in rows.splitlines() if path.startswith(f"{VERSIONS_DIR}/"))


def version_blobs(checkout: Path, ref: str) -> set[tuple[str, str]]:
    listing = _git(checkout, "ls-tree", f"{ref}:{VERSIONS_DIR}")
    return {(name, blob) for _mode, _kind, blob, name in (line.split(None, 3) for line in listing.splitlines())}


def reserved_ids(checkout: Path, base: str) -> frozenset[str]:
    try:
        listing = _git(checkout, "ls-tree", "--name-only", f"{base}:{REPAIRS_DIR}")
    except RenumberError:
        return frozenset()
    return frozenset(Path(name).stem for name in listing.split() if name.endswith(".json"))


def latest_notice(repo: str, n: int) -> Posted | None:
    pages = json.loads(_gh("api", "--paginate", "--slurp", f"repos/{repo}/issues/{n}/comments"))
    found: Posted | None = None
    for comment in (comment for page in pages for comment in page):
        match = MARKER_RE.search(comment.get("body") or "")
        if match and (comment.get("user") or {}).get("login") == BOT_LOGIN:
            found = Posted(comment["id"], match["head"], match["sha"])
    return found


def run(
    repo: str,
    checkout: Path,
    base: str,
    base_branch: str,
    dry_run: bool,
    skip: frozenset[int] = frozenset(),
    only: int | None = None,
    reason: str = "",
) -> int:
    base_revs = base_revisions(checkout, base)
    head = single_head(base_revs, base)
    base_blobs = version_blobs(checkout, base)
    main_reserved = reserved_ids(checkout, base)
    prs = [pr for pr in open_prs(repo, base_branch) if pr.number not in skip and (only is None or pr.number == only)]
    fetched = fetch_heads(checkout, prs)
    for pr in prs:
        if pr.number not in fetched:
            continue
        ref = PR_REF.format(n=pr.number)
        try:
            if version_blobs(checkout, ref) <= base_blobs:
                continue
            reserved = main_reserved | reserved_ids(checkout, ref)
            own_paths = own_revision_paths(repo, pr.number)
            text = notice(base_revs, base_revisions(checkout, ref), reserved, pr.number, own_paths)
        except (RenumberError, SyntaxError, ValueError, KeyError) as exc:
            print(f"#{pr.number}: skipped, {exc}", file=sys.stderr)
            continue
        posted = latest_notice(repo, pr.number)
        state = head if text is not None else RESOLVED
        action = decide(posted, state, pr.head_sha)
        if reason and text is not None and action == "skip":
            action = "edit"
        if text is not None and reason:
            text = f"{reason}\n\n{text}"
        if text is None and not own_paths:
            text = (
                f"Resolved: this pull request changes nothing under `{VERSIONS_DIR}/`, so it has no revision to "
                "re-parent or repair. Its older copies come from an earlier main, and merging `main` takes main's."
            )
        elif text is None:
            text = f"Resolved: this pull request's revisions now sit on main's head `{head}`."
        body = f"{text}\n\n{MARKER.format(head=state, sha=pr.head_sha)}{FOOTER}"
        if action == "skip":
            if state != RESOLVED:
                print(f"#{pr.number}: already told about {head}")
        elif dry_run:
            print(f"#{pr.number}: would {action}\n{body}\n")
        elif action == "edit" and posted is not None:
            _gh("api", "-X", "PATCH", f"repos/{repo}/issues/comments/{posted.comment_id}", "-f", f"body={body}")
            print(f"#{pr.number}: updated its notice")
        else:
            _gh("api", f"repos/{repo}/issues/{pr.number}/comments", "-f", f"body={body}")
            print(f"#{pr.number}: commented")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--repo", required=True, help="owner/name")
    parser.add_argument("--base", default="origin/main", help="git ref of the base branch's tip")
    parser.add_argument("--base-branch", default="main", help="branch the pull requests target")
    parser.add_argument("--dry-run", action="store_true", help="print the comments instead of posting them")
    parser.add_argument("--skip", default="", help="comma-separated pull request numbers to leave alone")
    parser.add_argument("--only", type=int, default=None, help="consider this pull request number alone")
    parser.add_argument("--reason", default="", help="a paragraph put ahead of the notice")
    args = parser.parse_args(argv)
    skip = frozenset(int(n) for n in args.skip.split(",") if n.strip())
    try:
        return run(args.repo, Path.cwd(), args.base, args.base_branch, args.dry_run, skip, args.only, args.reason)
    except RenumberError as exc:
        print(f"migration-reparent-notice: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
