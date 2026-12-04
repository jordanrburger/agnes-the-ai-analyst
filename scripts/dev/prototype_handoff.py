#!/usr/bin/env python3
from __future__ import annotations

import argparse
import datetime as dt
import re
import shutil
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from ui_flow import NOTES, PROTO_PREFIX, PROTOTYPE, evidence, sandbox_of

HANDOFF_FILE = "prototype/HANDOFF.md"
SCREENS_DIR = "prototype/screens"
BASE_CONFIG_KEY = "agnesprotobase"
DEFAULT_DAYS = 30
PLACEHOLDER = "(fill in)"
REVIEW_SECTION = "Frontend review"
SECTIONS = (
    "Intended behaviour",
    "Scenarios",
    "Routes and steps",
    "Before and after",
    "Simulated",
    "Open decisions",
    "Known defects",
    "Proposals",
    "What production still needs",
    REVIEW_SECTION,
)
NOTE_TO_SECTION = {
    "Open:": "Routes and steps",
    "Try:": "Routes and steps",
    "Simulated:": "Simulated",
    "Known defects:": "Known defects",
    "Existing defects:": "Known defects",
    "Questions:": "Open decisions",
    "Proposals:": "Proposals",
}
HEADER_LINE = re.compile(r"^(Branch|Owner|Base|Created|Expires|Status):\s*(.*)$", re.MULTILINE)
STATUS_VALUE = re.compile(r"^(open|accepted by .+|blocked: .+|archived)$")


def today_utc() -> dt.date:
    return dt.datetime.now(dt.UTC).date()


def git(root: Path, *args: str, check: bool = True) -> str:
    result = subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True, check=False)
    if check and result.returncode != 0:
        raise SystemExit(f"handoff: FAILED git {' '.join(args)}: {result.stderr.strip()}")
    return result.stdout.strip() if result.returncode == 0 else ""


def repo_root() -> Path:
    return Path(git(Path.cwd(), "rev-parse", "--show-toplevel"))


def current_branch(root: Path) -> str:
    return git(root, "symbolic-ref", "-q", "--short", "HEAD", check=False)


def base_commit(root: Path, branch: str) -> str:
    recorded = git(root, "config", "--get", f"branch.{branch}.{BASE_CONFIG_KEY}", check=False)
    if recorded:
        return recorded
    for candidate in ("origin/main", "main"):
        found = git(root, "merge-base", "HEAD", candidate, check=False)
        if found:
            return found
    raise SystemExit("handoff: FAILED no base commit: neither the prototype's recorded base nor main is known")


def note_lines(root: Path) -> dict[str, list[str]]:
    sections: dict[str, list[str]] = {name: [] for name in SECTIONS}
    note = evidence(sandbox_of(root), PROTOTYPE, NOTES[PROTOTYPE])
    if note is None or not note.is_file():
        return sections
    for line in note.read_text(encoding="utf-8").splitlines():
        for field, section in NOTE_TO_SECTION.items():
            if line.startswith(field):
                sections[section].append(f"- {line}")
    return sections


def copy_screens(root: Path, sources: list[str]) -> list[str]:
    copied: list[str] = []
    for source in sources:
        path = Path(source)
        if path.is_file():
            items, folder = [path], path.parent.name
        elif path.is_dir():
            items, folder = sorted(path.iterdir()), path.name
        else:
            raise SystemExit(f"handoff: FAILED --screens {source}: no such file or directory")
        target = root / SCREENS_DIR / folder
        target.mkdir(parents=True, exist_ok=True)
        for item in items:
            if item.suffix in (".png", ".md") and not item.name.endswith("-failed.png"):
                shutil.copy2(item, target / item.name)
                copied.append(f"{SCREENS_DIR}/{folder}/{item.name}")
    return copied


def render(branch: str, owner: str, base: str, days: int, sections: dict[str, list[str]], screens: list[str]) -> str:
    today = today_utc()
    if screens:
        sections["Before and after"] = [f"- `{path}`" for path in screens if path.endswith(".png")] + [
            f"- `{path}`" for path in screens if path.endswith(".md")
        ]
    lines = [
        f"# Prototype handoff: {branch.removeprefix(PROTO_PREFIX)}",
        "",
        f"Branch: {branch}",
        f"Owner: {owner}",
        f"Base: {base}",
        f"Created: {today.isoformat()}",
        f"Expires: {(today + dt.timedelta(days=days)).isoformat()}",
        "Status: open",
    ]
    for name in SECTIONS:
        lines += ["", f"## {name}", "", *(sections[name] or [PLACEHOLDER])]
    return "\n".join(lines) + "\n"


def init(args: argparse.Namespace) -> int:
    root = repo_root()
    branch = current_branch(root)
    if not branch.startswith(PROTO_PREFIX):
        print(f"handoff: FAILED on {branch or 'a detached HEAD'}; a handoff belongs on a {PROTO_PREFIX}* branch")
        return 1
    target = root / HANDOFF_FILE
    screens = copy_screens(root, args.screens or [])
    if target.exists():
        print(f"handoff: {HANDOFF_FILE} exists, left as it is; copied {len(screens)} files to {SCREENS_DIR}/")
        return 0
    owner = args.owner or git(root, "config", "user.name", check=False) or "unknown"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(
        render(branch, owner, base_commit(root, branch), args.days, note_lines(root), screens), encoding="utf-8"
    )
    print(f"handoff: wrote {HANDOFF_FILE} ({len(screens)} screen files); fill every '{PLACEHOLDER}' and commit it")
    return 0


def problems_in(text: str, today: dt.date) -> list[str]:
    header = dict(HEADER_LINE.findall(text))
    found = [
        f"missing header line {name}:"
        for name in ("Branch", "Owner", "Base", "Expires", "Status")
        if not header.get(name)
    ]
    status = header.get("Status", "")
    if status and not STATUS_VALUE.match(status):
        found.append(f"Status '{status}' is not open, accepted by <name> <date>, blocked: <reason> or archived")
    try:
        if dt.date.fromisoformat(header.get("Expires", "")) < today and status == "open":
            found.append(f"expired on {header['Expires']}: archive it or move the date")
    except ValueError:
        found.append(f"Expires '{header.get('Expires', '')}' is not a date (YYYY-MM-DD)")
    for name in SECTIONS:
        match = re.search(rf"^## {re.escape(name)}\n(.*?)(?=^## |\Z)", text, re.MULTILINE | re.DOTALL)
        body = match.group(1).strip() if match else ""
        if not match:
            found.append(f"missing section ## {name}")
        elif (not body or body == PLACEHOLDER) and not (name == REVIEW_SECTION and status in ("open", "archived")):
            found.append(f"section ## {name} is empty")
    return found


def check(_args: argparse.Namespace) -> int:
    root = repo_root()
    target = root / HANDOFF_FILE
    if not target.is_file():
        print(f"handoff: FAILED {HANDOFF_FILE} does not exist; run `prototype_handoff.py init`")
        return 1
    found = problems_in(target.read_text(encoding="utf-8"), today_utc())
    for problem in found:
        print(f"handoff: {problem}")
    print("handoff: OK" if not found else f"handoff: FAILED {len(found)} problems")
    return 0 if not found else 1


def expired(_args: argparse.Namespace) -> int:
    root = repo_root()
    refs = git(
        root,
        "for-each-ref",
        "--format=%(refname:short)",
        f"refs/heads/{PROTO_PREFIX}",
        f"refs/remotes/origin/{PROTO_PREFIX}",
    )
    today = today_utc()
    count = 0
    for ref in refs.splitlines():
        text = git(root, "show", f"{ref}:{HANDOFF_FILE}", check=False)
        header = dict(HEADER_LINE.findall(text))
        expires = header.get("Expires", "")
        if not text:
            print(f"{ref}: no handoff")
        elif header.get("Status") == "open" and expires and expires < today.isoformat():
            print(f"{ref}: expired {expires}, owner {header.get('Owner', 'unknown')}")
            count += 1
    print(f"handoff: {count} expired")
    return 0


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="prototype_handoff.py")
    commands = parser.add_subparsers(dest="command", required=True)
    start = commands.add_parser("init")
    start.add_argument("--owner")
    start.add_argument("--days", type=int, default=DEFAULT_DAYS)
    start.add_argument("--screens", action="append", metavar="DIR_OR_FILE")
    start.set_defaults(run=init)
    commands.add_parser("check").set_defaults(run=check)
    commands.add_parser("expired").set_defaults(run=expired)
    args = parser.parse_args(argv)
    return args.run(args)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
