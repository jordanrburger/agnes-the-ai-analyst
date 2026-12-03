#!/usr/bin/env python3
from __future__ import annotations

import json
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

DEFECTS = Path(__file__).resolve().parent / "defects.json"
ORIGIN_NOTE = "agnes-blindspot-origin"
USAGE = "usage: blindspot.py plant | remove | list | status"


class BlindspotError(Exception):
    pass


@dataclass(frozen=True)
class Defect:
    id: str
    screen: str
    scripted: bool
    check: str | None
    description: str
    file: str
    anchor: str
    replacement: str


@dataclass(frozen=True)
class Plan:
    branch: str
    defects: list[Defect]


def load_plan() -> Plan:
    raw = json.loads(DEFECTS.read_text(encoding="utf-8"))
    return Plan(branch=raw["branch"], defects=[Defect(**item) for item in raw["defects"]])


def git(root: Path, *args: str) -> str:
    result = subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True, check=False)
    if result.returncode != 0:
        raise BlindspotError(f"git {' '.join(args)}: {result.stderr.strip() or result.stdout.strip()}")
    return result.stdout.strip()


def repo_root() -> Path:
    return Path(git(Path.cwd(), "rev-parse", "--show-toplevel"))


def origin_note(root: Path) -> Path:
    return Path(git(root, "rev-parse", "--absolute-git-dir")) / ORIGIN_NOTE


def tracked_changes(root: Path) -> list[str]:
    out = git(root, "status", "--porcelain", "--untracked-files=no")
    return [line for line in out.splitlines() if line.strip()]


def swap(root: Path, defects: list[Defect], find: str, put: str) -> list[str]:
    texts: dict[str, str] = {}
    for d in defects:
        texts.setdefault(d.file, (root / d.file).read_text(encoding="utf-8"))
    problems = []
    for d in defects:
        old, new = getattr(d, find), getattr(d, put)
        count = texts[d.file].count(old)
        if count != 1:
            problems.append(f"{d.id}: expected the {find} once in {d.file}, found it {count} times")
            continue
        texts[d.file] = texts[d.file].replace(old, new, 1)
    if problems:
        return problems
    for rel, text in texts.items():
        (root / rel).write_text(text, encoding="utf-8")
    return []


def plant(root: Path, plan: Plan) -> None:
    branch = git(root, "rev-parse", "--abbrev-ref", "HEAD")
    if branch == plan.branch:
        raise BlindspotError(f"already on {plan.branch}; run remove first")
    if tracked_changes(root):
        raise BlindspotError("the checkout has uncommitted changes; commit them first")
    git(root, "switch", "-c", plan.branch)
    origin_note(root).write_text(f"{branch}\n{git(root, 'rev-parse', 'HEAD')}\n", encoding="utf-8")
    problems = swap(root, plan.defects, "anchor", "replacement")
    if problems:
        git(root, "switch", branch)
        git(root, "branch", "-D", plan.branch)
        origin_note(root).unlink(missing_ok=True)
        raise BlindspotError("nothing planted: " + "; ".join(problems))
    print(f"blindspot: planted {len(plan.defects)} defects on {plan.branch} (uncommitted), from {branch}")
    for d in plan.defects:
        print(f"  {d.id} [{'scripted' if d.scripted else 'person'}] {d.screen}: {d.description}")


def remove(root: Path, plan: Plan) -> None:
    if git(root, "rev-parse", "--abbrev-ref", "HEAD") != plan.branch:
        raise BlindspotError(f"not on {plan.branch}; nothing to remove")
    problems = swap(root, plan.defects, "replacement", "anchor")
    if problems:
        raise BlindspotError("nothing removed: " + "; ".join(problems))
    left = tracked_changes(root)
    if left:
        raise BlindspotError("planted defects removed, but other changes remain: " + ", ".join(left))
    note = origin_note(root)
    recorded = note.read_text(encoding="utf-8").split() if note.is_file() else []
    back = recorded[0] if recorded else ""
    if not back:
        raise BlindspotError(f"planted defects removed; switch back yourself and delete {plan.branch}")
    if len(recorded) < 2 or git(root, "rev-parse", "HEAD") != recorded[1]:
        raise BlindspotError(
            f"planted defects removed, but {plan.branch} has commits made after planting; "
            f"move them to another branch, then delete {plan.branch} yourself"
        )
    git(root, "switch", back)
    git(root, "branch", "-D", plan.branch)
    note.unlink()
    print(f"blindspot: removed every planted defect, back on {back}, {plan.branch} deleted")


def listing(plan: Plan) -> None:
    for d in plan.defects:
        check = d.check or "no scripted check"
        print(f"{d.id}\t{d.screen}\t{'scripted' if d.scripted else 'person'}\t{check}\t{d.description}")


def status(root: Path, plan: Plan) -> None:
    branch = git(root, "rev-parse", "--abbrev-ref", "HEAD")
    if branch != plan.branch:
        print(f"blindspot: not planted (on {branch})")
        return
    texts = {d.file: (root / d.file).read_text(encoding="utf-8") for d in plan.defects}
    planted = [d.id for d in plan.defects if d.replacement in texts[d.file]]
    print(f"blindspot: on {plan.branch}, {len(planted)} of {len(plan.defects)} defects planted")


def main(argv: list[str]) -> int:
    if len(argv) != 2 or argv[1] not in ("plant", "remove", "list", "status"):
        print(USAGE, file=sys.stderr)
        return 2
    try:
        plan = load_plan()
        if argv[1] == "list":
            listing(plan)
            return 0
        root = repo_root()
        {"plant": plant, "remove": remove, "status": status}[argv[1]](root, plan)
        return 0
    except BlindspotError as exc:
        print(f"blindspot: FAILED {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
